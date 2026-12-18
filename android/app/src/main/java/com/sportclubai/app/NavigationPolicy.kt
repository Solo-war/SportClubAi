package com.sportclubai.app

import java.net.URI

object NavigationPolicy {
    fun parse(url: String): URI? = runCatching { URI(url) }.getOrNull()

    private fun port(uri: URI) = if (uri.port == -1) 443 else uri.port

    private fun sameOrigin(uri: URI, configuredOrigin: URI): Boolean =
        uri.scheme.equals("https", true) && uri.host != null && uri.userInfo == null &&
            uri.host.equals(configuredOrigin.host, true) && port(uri) == port(configuredOrigin)

    private fun safePath(uri: URI): Boolean {
        val path = uri.path ?: return false
        return path.split('/').none { it == "." || it == ".." } &&
            path.none { it == '\\' || it == '%' || it.code < 32 || it.code == 127 } &&
            !uri.rawPath.contains("%2f", ignoreCase = true)
    }

    private fun under(path: String, prefix: String) = path == prefix || path.startsWith("$prefix/")

    fun isInternal(uri: URI, configuredOrigin: URI): Boolean =
        sameOrigin(uri, configuredOrigin) && safePath(uri) &&
            (under(uri.path, "/app") || under(uri.path, "/api/v1"))

    fun isResource(uri: URI, configuredOrigin: URI): Boolean =
        isInternal(uri, configuredOrigin) || sameOrigin(uri, configuredOrigin) && safePath(uri) &&
            (under(uri.path, "/assets") || uri.path == "/favicon.ico")

    fun isBrowserLink(uri: URI): Boolean =
        (uri.scheme.equals("https", true) || uri.scheme.equals("http", true)) &&
            uri.host != null && uri.userInfo == null && (uri.port == -1 || uri.port in 1..65535)
}
