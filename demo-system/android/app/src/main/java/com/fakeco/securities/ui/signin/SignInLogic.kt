// The parts of the sign-in screen that do not draw: grouping, search, URL checks and the sign-in calls.
package com.fakeco.securities.ui.signin

import com.fakeco.securities.api.ApiClient
import com.fakeco.securities.api.ApiError
import com.fakeco.securities.api.Person
import com.fakeco.securities.api.Role
import com.fakeco.securities.api.SessionStore
import com.fakeco.securities.telemetry.Telemetry
import io.opentelemetry.api.logs.Severity
import kotlinx.coroutines.CancellationException
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/** The staff sections in screen order, as in the web app. */
val STAFF_ROLES = listOf(Role.SUPPORT, Role.OPERATIONS, Role.COMPLIANCE)

/** Staff by role in [STAFF_ROLES] order, each in server order. Roles without anyone are left out. */
fun staffByRole(staff: List<Person>): List<Pair<Role, List<Person>>> {
    val byRole = staff.groupBy { it.role }
    return STAFF_ROLES.mapNotNull { role -> byRole[role]?.let { role to it } }
}

/** The customers whose name, id, email or note contains [query], ignoring case. A blank query matches all. */
fun filterCustomers(customers: List<Person>, query: String): List<Person> {
    val needle = query.trim()
    if (needle.isEmpty()) return customers
    return customers.filter { c -> listOf(c.name, c.id, c.email, c.note).any { it.contains(needle, ignoreCase = true) } }
}

/** Why [url] cannot be a server or OTLP address, or null when it can. Blank is allowed (it means the default). */
fun urlProblem(url: String): String? {
    val u = url.trim()
    if (u.isEmpty()) return null
    return if (u.toHttpUrlOrNull() == null) "Enter an http:// or https:// address, for example http://192.168.1.20:30080" else null
}

/** The OTLP base URL [AppSettings] will give for these entries: the override, or <server>/otlp. */
fun effectiveOtlpUrl(server: String, otlpOverride: String, defaultServer: String): String {
    fun clean(s: String) = s.trim().trimEnd('/')
    return clean(otlpOverride).ifEmpty { "${clean(server).ifEmpty { clean(defaultServer) }}/otlp" }
}

/**
 * Signs in as [userId] and returns the person, with account_id for a customer.
 *
 * The token is stored before GET /api/me, which needs it; when /api/me fails the person from the
 * login response is kept, as in the web app (auth.tsx). Emits app.sign_in, or logs
 * "sign in failed: <code>" and rethrows.
 */
suspend fun signIn(api: ApiClient, session: SessionStore, userId: String): Person {
    val person = try {
        val res = api.login(userId)
        session.set(res.token, res.user)
        val me = try {
            api.me()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            null
        }
        if (me != null) session.set(res.token, me)
        me ?: res.user
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        Telemetry.log(Severity.WARN, "sign in failed: ${(e as? ApiError)?.code ?: e.javaClass.simpleName}")
        throw e
    }
    // The persona attributes come from session.person, which session.set has updated.
    Telemetry.event("app.sign_in")
    return person
}
