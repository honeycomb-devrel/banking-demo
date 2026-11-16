package com.fakeco.securities.ui.customer

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.fragment.app.Fragment
import androidx.fragment.compose.content
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import com.fakeco.securities.ui.FakeCoTheme
import com.fakeco.securities.ui.app
import com.fakeco.securities.ui.navigator
import com.fakeco.securities.ui.rememberLoad

/** The customer dashboard: balances, allocation, the Concierge, recent conversations and notifications. */
class CustomerHomeFragment : Fragment() {
    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View = content {
        val person by app.session.person.collectAsState()
        val summary = rememberLoad { app.api.summary() }
        val conversations = rememberLoad { app.api.conversations() }
        val notifications = rememberLoad { app.api.notifications() }

        // The first resume follows the first load; later ones (back from the chat, back from the
        // background) load again so new conversations and notifications show up.
        val firstResume = remember { booleanArrayOf(true) }
        LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
            if (firstResume[0]) {
                firstResume[0] = false
            } else {
                summary.reload()
                conversations.reload()
                notifications.reload()
            }
        }

        FakeCoTheme {
            CustomerHome(
                person = person,
                summary = summary.value,
                conversations = conversations.value,
                notifications = notifications.value,
                onSwitchPerson = { navigator.signOut() },
                onAskConcierge = { navigator.showChat(null) },
                onOpenConversation = { navigator.showChat(it) },
            )
        }
    }
}
