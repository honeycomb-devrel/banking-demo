package com.fakeco.securities.api

import android.app.Application
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.fakeco.securities.AppSettings
import kotlinx.coroutines.test.runTest
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

@RunWith(AndroidJUnit4::class)
@Config(application = Application::class)
class ApiClientTest {
    private val server = MockWebServer()
    private lateinit var session: SessionStore
    private lateinit var api: ApiClient

    @Before
    fun setUp() {
        server.start()
        val ctx = RuntimeEnvironment.getApplication()
        val settings = AppSettings(ctx).apply { serverUrl = server.url("/").toString() }
        session = SessionStore(ctx)
        api = ApiClient(settings, session, "0.2.0-demo")
    }

    @After
    fun tearDown() {
        server.close()
    }

    @Test
    fun `chat posts the spec body with token and app version`() = runTest {
        session.set("tok-1", Person("CUS-0001", Role.CUSTOMER, "Dana Ruiz"))
        server.enqueue(
            MockResponse.Builder()
                .body("""{"conversation_id": "c1", "message": {"id": 9, "role": "assistant", "text": "Hi", "cards": []}}""")
                .build(),
        )

        val res = api.chat(null, "Show my portfolio", chip = true)

        val req = server.takeRequest()
        assertEquals("/api/chat", req.url.encodedPath)
        assertEquals("Bearer tok-1", req.headers["Authorization"])
        assertEquals("0.2.0-demo", req.headers["x-app-version"])
        assertEquals("""{"conversation_id":null,"message":"Show my portfolio","chip":true}""", req.body!!.utf8())
        assertEquals("c1", res.response.conversationId)
    }

    @Test
    fun `401 with a token signs out and the error carries the server message`() = runTest {
        session.set("old", Person("CUS-0001", Role.CUSTOMER, "Dana Ruiz"))
        var unauthorized = false
        api.onUnauthorized = { unauthorized = true }
        server.enqueue(
            MockResponse.Builder().code(401).body("""{"error": {"code": "unauthorized", "message": "sign in again"}}""").build(),
        )

        try {
            api.summary()
            fail("expected ApiError")
        } catch (e: ApiError) {
            assertEquals(401, e.status)
            assertEquals("unauthorized", e.code)
            assertEquals("sign in again", e.message)
        }
        assertTrue(unauthorized)
    }

    @Test
    fun `unreachable server is status 0`() = runTest {
        server.close()
        try {
            api.personas()
            fail("expected ApiError")
        } catch (e: ApiError) {
            assertEquals(0, e.status)
            assertEquals("network", e.code)
        }
    }
}
