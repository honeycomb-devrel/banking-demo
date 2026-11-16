package com.fakeco.securities.ui.signin

import android.app.Application
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.fakeco.securities.AppSettings
import com.fakeco.securities.api.ApiClient
import com.fakeco.securities.api.ApiError
import com.fakeco.securities.api.Person
import com.fakeco.securities.api.Role
import com.fakeco.securities.api.SessionStore
import kotlinx.coroutines.test.runTest
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config

// Plain Application: FakeCoApp would start the telemetry agent.
@RunWith(AndroidJUnit4::class)
@Config(application = Application::class)
class SignInLogicTest {
    private fun person(id: String, role: Role, name: String, email: String = "", note: String = "") = Person(id, role, name, email, note)

    @Test
    fun staffIsGroupedInRoleOrderKeepingServerOrderWithinARole() {
        // The server sorts staff by id, so compliance comes first; the screen shows support first.
        val lee = person("CMP-lee", Role.COMPLIANCE, "Lee Tran")
        val kai = person("OPS-kai", Role.OPERATIONS, "Kai Jensen")
        val mia = person("OPS-mia", Role.OPERATIONS, "Mia Rossi")
        val ben = person("SUP-ben", Role.SUPPORT, "Ben Ortiz")
        val ava = person("SUP-ava", Role.SUPPORT, "Ava Chen")
        val stray = person("CUS-0001", Role.CUSTOMER, "Dana Ruiz")

        assertEquals(
            listOf(Role.SUPPORT to listOf(ben, ava), Role.OPERATIONS to listOf(kai, mia), Role.COMPLIANCE to listOf(lee)),
            staffByRole(listOf(lee, kai, ben, stray, mia, ava)),
        )
        assertEquals(listOf(Role.OPERATIONS to listOf(kai)), staffByRole(listOf(kai)))
    }

    @Test
    fun searchMatchesNameIdEmailAndNoteIgnoringCaseAndSpaces() {
        val dana = person("CUS-0001", Role.CUSTOMER, "Dana Ruiz", "dana.ruiz@example.com", "12 holdings")
        val marcus = person("CUS-0042", Role.CUSTOMER, "Marcus Okafor", "marcus.okafor@example.com", "7 holdings")
        val whale = person("CUS-0058", Role.CUSTOMER, "Priya Shah", "p.shah@example.com", "Whale: 140 holdings")
        val jordan = person("CUS-0003", Role.CUSTOMER, "Jordan Park", "jordan@danaher.example", "9 holdings")
        val all = listOf(dana, marcus, whale, jordan)

        assertEquals(all, filterCustomers(all, ""))
        assertEquals(all, filterCustomers(all, "   "))
        assertEquals(listOf(dana, jordan), filterCustomers(all, "  DANA ")) // name, and email of someone else
        assertEquals(listOf(marcus), filterCustomers(all, "cus-0042")) // id
        assertEquals(listOf(whale), filterCustomers(all, "whale")) // note
        assertEquals(listOf(whale), filterCustomers(all, "p.shah@")) // email only
        assertEquals(listOf(dana, marcus, whale, jordan), filterCustomers(all, "holdings"))
        assertEquals(emptyList<Person>(), filterCustomers(all, "zebra"))
    }

    @Test
    fun urlsMustBeHttpOrEmpty() {
        assertNull(urlProblem(""))
        assertNull(urlProblem(" http://10.0.2.2:30080/ "))
        assertNull(urlProblem("https://collector.example/otlp"))
        assertNotNull(urlProblem("10.0.2.2:30080"))
        assertNotNull(urlProblem("ftp://10.0.2.2"))
    }

    @Test
    fun otlpEndpointIsTheOverrideOrServerSlashOtlp() {
        assertEquals("http://c:4318", effectiveOtlpUrl("http://s:1", " http://c:4318/ ", "http://d:2"))
        assertEquals("http://s:1/otlp", effectiveOtlpUrl("http://s:1/", "", "http://d:2"))
        assertEquals("http://d:2/otlp", effectiveOtlpUrl("  ", "", "http://d:2"))
    }

    // signIn against a fake server.

    private lateinit var server: MockWebServer
    private lateinit var session: SessionStore
    private lateinit var api: ApiClient

    @Before
    fun setUp() {
        server = MockWebServer().apply { start() }
        val context = ApplicationProvider.getApplicationContext<Application>()
        val settings = AppSettings(context).apply { serverUrl = server.url("/").toString() }
        session = SessionStore(context)
        api = ApiClient(settings, session, "test")
    }

    @After
    fun tearDown() {
        server.close()
    }

    private fun json(body: String, code: Int = 200) =
        server.enqueue(MockResponse.Builder().code(code).addHeader("Content-Type", "application/json").body(body).build())

    private val danaJson = """{"id":"CUS-0001","role":"customer","name":"Dana Ruiz","email":"dana.ruiz@example.com","note":"12 holdings"}"""

    @Test
    fun signInCallsMeWithTheNewTokenAndKeepsTheAccountId() = runTest {
        session.set("old-token", person("SUP-ava", Role.SUPPORT, "Ava Chen"))
        json("""{"token":"new-token","user":$danaJson}""")
        json(danaJson.dropLast(1) + ""","account_id":"ACC-0001"}""")

        val me = signIn(api, session, "CUS-0001")

        assertEquals("ACC-0001", me.accountId)
        assertEquals(me, session.person.value)
        assertEquals("new-token", session.token)
        val login = server.takeRequest()
        assertEquals("/api/login", login.url.encodedPath)
        assertEquals("""{"user_id":"CUS-0001"}""", login.body?.utf8())
        val meCall = server.takeRequest()
        assertEquals("/api/me", meCall.url.encodedPath)
        assertEquals("Bearer new-token", meCall.headers["Authorization"])
    }

    @Test
    fun signInKeepsTheLoginPersonWhenMeFails() = runTest {
        json("""{"token":"t","user":$danaJson}""")
        json("""{"error":{"code":"boom","message":"down"}}""", code = 500)

        val me = signIn(api, session, "CUS-0001")

        assertEquals("Dana Ruiz", me.name)
        assertNull(me.accountId)
        assertEquals(me, session.person.value)
        assertEquals("t", session.token)
    }

    @Test
    fun failedLoginThrowsAndLeavesTheSessionAlone() = runTest {
        json("""{"error":{"code":"unknown_user","message":"No such person"}}""", code = 404)

        try {
            signIn(api, session, "CUS-9999")
            fail("expected ApiError")
        } catch (e: ApiError) {
            assertEquals("unknown_user", e.code)
            assertEquals("No such person", e.message)
        }
        assertNull(session.person.value)
        assertNull(session.token)
        assertEquals(1, server.requestCount)
    }
}
