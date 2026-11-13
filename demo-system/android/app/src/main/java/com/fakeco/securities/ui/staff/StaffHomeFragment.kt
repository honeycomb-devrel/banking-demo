package com.fakeco.securities.ui.staff

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.fragment.app.Fragment
import androidx.fragment.compose.content
import com.fakeco.securities.api.Role
import com.fakeco.securities.ui.FakeCoTheme
import com.fakeco.securities.ui.POLL_MS
import com.fakeco.securities.ui.app
import com.fakeco.securities.ui.navigator
import com.fakeco.securities.ui.rememberLoad

/** Home of support, operations and compliance staff: a read-only view of their role's main list, refreshed every 5 s as in the web app. */
class StaffHomeFragment : Fragment() {
    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View = content {
        // Null for a moment after "Switch person", before the sign-in screen replaces this one.
        val person by app.session.person.collectAsState()
        val p = person ?: return@content
        FakeCoTheme {
            StaffHome(p, onSwitchPerson = { navigator.signOut() }) {
                when (p.role) {
                    Role.SUPPORT -> SupportHome(rememberLoad(pollMs = POLL_MS) { app.api.supportConversations(limit = 30) }.value)
                    Role.OPERATIONS -> OperationsHome(
                        rememberLoad(pollMs = POLL_MS) { app.api.opsServices() }.value,
                        rememberLoad(pollMs = POLL_MS) { app.api.opsQueues() }.value,
                    )
                    Role.COMPLIANCE -> ComplianceHome(rememberLoad(pollMs = POLL_MS) { app.api.holds() }.value)
                    Role.CUSTOMER -> {}
                }
            }
        }
    }
}
