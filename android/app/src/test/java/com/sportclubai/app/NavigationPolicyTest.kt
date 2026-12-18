package com.sportclubai.app

import org.junit.Assert.*
import org.junit.Test
import java.net.URI

class NavigationPolicyTest {
    private val origin = URI("https://club.example")

    @Test fun exactOriginAndPublicPath() {
        listOf("https://club.example/app", "https://CLUB.example:443/app/login",
            "https://club.example/app/plans/current?x=1#today", "https://club.example/api/v1/messages")
            .forEach { assertTrue(it, NavigationPolicy.isInternal(URI(it), origin)) }
        listOf("https://evil.example/app", "https://club.example.evil/app",
            "https://club.example@evil.example/app", "https://evil.example@club.example/app",
            "http://club.example/app", "https://club.example:444/app", "https://club.example/application",
            "https://club.example/api/v10", "https://club.example/internal/v1", "https://club.example/app/../internal",
            "https://club.example/app/%2e%2e/internal", "https://club.example/app/%2finternal",
            "https://club.example/app/%252e%252e/internal", "file:///app", "content://club.example/app",
            "javascript:alert(1)", "intent://club.example/app", "https://club.example./app")
            .forEach { assertFalse(it, NavigationPolicy.isInternal(URI(it), origin)) }
    }

    @Test fun effectivePortMustMatch() {
        val alternate = URI("https://club.example:8443")
        assertTrue(NavigationPolicy.isInternal(URI("https://club.example:8443/app"), alternate))
        assertFalse(NavigationPolicy.isInternal(URI("https://club.example/app"), alternate))
    }

    @Test fun assetsOnlyAsTrustedSubresources() {
        val asset = URI("https://club.example/assets/app.js")
        assertTrue(NavigationPolicy.isResource(asset, origin))
        assertFalse(NavigationPolicy.isInternal(asset, origin))
        assertFalse(NavigationPolicy.isResource(URI("https://evil.example/assets/app.js"), origin))
        assertFalse(NavigationPolicy.isResource(URI("https://club.example/assets/../internal"), origin))
    }

    @Test fun externalRedirectAndUnsafeSchemes() {
        val redirect = URI("https://other.example/app")
        assertFalse(NavigationPolicy.isInternal(redirect, origin))
        assertTrue(NavigationPolicy.isBrowserLink(redirect))
        assertTrue(NavigationPolicy.isBrowserLink(URI("http://other.example/app")))
        assertFalse(NavigationPolicy.isBrowserLink(URI("https://club.example@evil.example/app")))
        assertFalse(NavigationPolicy.isBrowserLink(URI("javascript:alert(1)")))
    }
}
