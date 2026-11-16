package com.fakeco.securities.api

import android.content.Context
import androidx.core.content.edit
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * The signed-in person and their token, kept across app restarts. [person] is observable so
 * the screens follow sign-in and sign-out; telemetry reads [person] for every span and log record.
 */
class SessionStore(context: Context) {
    private val prefs = context.getSharedPreferences("fakeco.session", Context.MODE_PRIVATE)
    private val _person = MutableStateFlow(
        prefs.getString(KEY_PERSON, null)?.let { runCatching { ApiJson.decodeFromString<Person>(it) }.getOrNull() },
    )

    val person: StateFlow<Person?> = _person.asStateFlow()

    val token: String?
        get() = prefs.getString(KEY_TOKEN, null)

    fun set(token: String, person: Person) {
        prefs.edit {
            putString(KEY_TOKEN, token)
            putString(KEY_PERSON, ApiJson.encodeToString(person))
        }
        _person.value = person
    }

    fun clear() {
        prefs.edit { clear() }
        _person.value = null
    }

    private companion object {
        const val KEY_TOKEN = "token"
        const val KEY_PERSON = "person"
    }
}
