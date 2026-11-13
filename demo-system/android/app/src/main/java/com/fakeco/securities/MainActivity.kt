package com.fakeco.securities

import android.os.Bundle
import androidx.activity.enableEdgeToEdge
import androidx.fragment.app.Fragment
import androidx.fragment.app.FragmentActivity
import androidx.fragment.app.commit
import com.fakeco.securities.api.Person
import com.fakeco.securities.api.Role
import com.fakeco.securities.ui.Navigator
import com.fakeco.securities.ui.chat.ChatFragment
import com.fakeco.securities.ui.customer.CustomerHomeFragment
import com.fakeco.securities.ui.signin.SignInFragment
import com.fakeco.securities.ui.staff.StaffHomeFragment

/**
 * The only activity. Each screen is a Fragment with Compose content, so the agent's activity
 * and fragment lifecycle instrumentation see every screen change, and app.screen.name on
 * spans and log records is the fragment's class name.
 */
class MainActivity : FragmentActivity(), Navigator {
    private val app get() = application as FakeCoApp

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        app.api.onUnauthorized = { runOnUiThread { signOut() } }
        if (savedInstanceState == null) {
            val person = app.session.person.value
            if (person == null) showSignIn() else showHome(person)
        }
    }

    override fun showSignIn() {
        supportFragmentManager.popBackStack(null, androidx.fragment.app.FragmentManager.POP_BACK_STACK_INCLUSIVE)
        replace(SignInFragment(), addToBackStack = false)
    }

    override fun showHome(person: Person) {
        supportFragmentManager.popBackStack(null, androidx.fragment.app.FragmentManager.POP_BACK_STACK_INCLUSIVE)
        replace(if (person.role == Role.CUSTOMER) CustomerHomeFragment() else StaffHomeFragment(), addToBackStack = false)
    }

    override fun showChat(conversationId: String?) {
        replace(ChatFragment.newInstance(conversationId), addToBackStack = true)
    }

    override fun signOut() {
        app.session.clear()
        showSignIn()
    }

    override fun back() {
        onBackPressedDispatcher.onBackPressed()
    }

    private fun replace(fragment: Fragment, addToBackStack: Boolean) {
        supportFragmentManager.commit {
            setReorderingAllowed(true)
            replace(R.id.content, fragment)
            if (addToBackStack) addToBackStack(fragment.javaClass.simpleName)
        }
    }
}
