import java.net.URI

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val configuredUrl = providers.gradleProperty("SPORTCLUB_BASE_URL")
    .orElse(providers.environmentVariable("SPORTCLUB_BASE_URL"))
val origin = URI(configuredUrl.getOrElse("https://sportclubai.invalid"))
require(origin.scheme == "https" && origin.host != null && origin.userInfo == null &&
    (origin.port == -1 || origin.port in 1..65535) && origin.rawPath in listOf("", "/") &&
    origin.rawQuery == null && origin.rawFragment == null) {
    "SPORTCLUB_BASE_URL must be an HTTPS origin without credentials, path, query or fragment"
}

android {
    namespace = "com.sportclubai.app"
    compileSdk = 36
    buildToolsVersion = "35.0.0"

    defaultConfig {
        applicationId = "com.sportclubai.app"
        minSdk = 28
        targetSdk = 36
        versionCode = 1
        versionName = "1.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("String", "SPORTCLUB_BASE_URL", "\"${origin.toASCIIString().trimEnd('/')}\"")
    }
    buildFeatures { buildConfig = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin { jvmToolchain(17) }

tasks.matching { it.name == "preReleaseBuild" }.configureEach {
    doFirst {
        require(configuredUrl.isPresent && !origin.host.equals("sportclubai.invalid", ignoreCase = true)) {
            "An explicit SPORTCLUB_BASE_URL is required for release"
        }
    }
}

dependencies {
    implementation("androidx.health.connect:connect-client:1.1.0")
    implementation("androidx.activity:activity-ktx:1.10.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    testImplementation("junit:junit:4.13.2")
    androidTestImplementation("androidx.test:core:1.6.1")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
}
