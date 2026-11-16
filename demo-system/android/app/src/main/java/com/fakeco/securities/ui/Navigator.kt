package com.fakeco.securities.ui

import androidx.fragment.app.Fragment
import com.fakeco.securities.FakeCoApp
import com.fakeco.securities.api.Person

/** Screen changes; MainActivity implements it. */
interface Navigator {
    fun showSignIn()

    /** The home screen of the person's role: customer dashboard or staff home. */
    fun showHome(person: Person)

    /** The Concierge chat; null opens a new conversation. */
    fun showChat(conversationId: String? = null)

    fun signOut()

    fun back()
}

val Fragment.app: FakeCoApp
    get() = requireActivity().application as FakeCoApp

val Fragment.navigator: Navigator
    get() = requireActivity() as Navigator
