package com.fakeco.securities.ui.chat

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.activity.compose.BackHandler
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.core.os.bundleOf
import androidx.fragment.app.Fragment
import androidx.fragment.app.viewModels
import androidx.fragment.compose.content
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.fakeco.securities.api.Person
import com.fakeco.securities.ui.FakeCoTheme
import com.fakeco.securities.ui.app
import com.fakeco.securities.ui.navigator
import kotlinx.coroutines.delay

/** The Concierge chat. [ARG_CONVERSATION_ID] opens a conversation; without it a new one starts. */
class ChatFragment : Fragment() {
    private val vm: ChatViewModel by viewModels {
        viewModelFactory { initializer { ChatViewModel(app.api.asChatBackend(), arguments?.getString(ARG_CONVERSATION_ID)) } }
    }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View = content {
        val person by app.session.person.collectAsStateWithLifecycle()
        FakeCoTheme {
            ChatRoute(vm, person, onBack = { navigator.back() }, onSwitchPerson = { navigator.signOut() })
        }
    }

    companion object {
        const val ARG_CONVERSATION_ID = "conversation_id"

        fun newInstance(conversationId: String?) = ChatFragment().apply { arguments = bundleOf(ARG_CONVERSATION_ID to conversationId) }
    }
}

/** Connects [ChatScreen] to the ViewModel: the waiting clock, polling while visible, and back from the list. */
@Composable
private fun ChatRoute(vm: ChatViewModel, person: Person?, onBack: () -> Unit, onSwitchPerson: () -> Unit) {
    val state by vm.state.collectAsStateWithLifecycle()
    val waitingSince = (state.phase as? Phase.Waiting)?.sinceMillis
    val now by produceState(System.currentTimeMillis(), waitingSince) {
        while (waitingSince != null) {
            value = System.currentTimeMillis()
            delay(1_000)
        }
    }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    LaunchedEffect(lifecycle) { lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) { vm.pollWhileVisible() } }
    BackHandler(enabled = state.showingList) { vm.showChat() }
    val callbacks = remember(vm) {
        ChatCallbacks(
            onBack = onBack,
            onSwitchPerson = onSwitchPerson,
            onShowList = vm::showList,
            onShowChat = vm::showChat,
            onOpen = vm::open,
            onDraftChange = vm::setDraft,
            onSend = vm::send,
            onFill = vm::fill,
            onRetry = vm::retry,
            onRate = vm::rate,
        )
    }
    ChatScreen(state, person, now, callbacks)
}
