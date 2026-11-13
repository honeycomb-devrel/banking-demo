plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
    // Rewrites OkHttpClient.Builder.build() so every client gets the OpenTelemetry interceptors.
    alias(libs.plugins.byteBuddy)
    // JVM screenshot tests: ./gradlew recordRoborazziDebug writes app/build/outputs/roborazzi/*.png
    alias(libs.plugins.roborazzi)
}

fun quoted(value: String) = "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "com.fakeco.securities"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.fakeco.securities"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        // Sent as x-app-version on /api calls and as service.version; 0.2.0-demo is the newest app
        // version the demo backend knows (fault app_hang_on_send targets it).
        versionName = "0.2.0-demo"

        buildConfigField("String", "DEFAULT_SERVER_URL", quoted(providers.gradleProperty("fakecoServerUrl").getOrElse("http://10.0.2.2:30080")))
        buildConfigField("String", "DEFAULT_OTLP_URL", quoted(providers.gradleProperty("fakecoOtlpUrl").getOrElse("")))
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // A demo app: sign release builds with the debug key so they install anywhere.
            signingConfig = signingConfigs["debug"]
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
        // The OpenTelemetry SDK uses java.time and other Java 8+ APIs.
        isCoreLibraryDesugaringEnabled = true
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
        unitTests.isIncludeAndroidResources = true
    }
}

kotlin {
    compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) }
}

dependencies {
    implementation(libs.otel.android.agent)
    implementation(libs.otel.android.instrumentation)
    implementation(libs.otel.okhttp.library)
    byteBuddy(libs.otel.okhttp.agent)
    implementation(libs.otel.api.incubator)
    implementation(libs.otel.exporter.otlp)

    implementation(libs.okhttp)
    implementation(libs.kotlinx.serialization.json)

    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.fragment.ktx)
    implementation(libs.androidx.fragment.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.compose.material3)
    debugImplementation(libs.androidx.compose.ui.tooling)

    coreLibraryDesugaring(libs.desugar.jdk.libs)

    testImplementation(libs.junit)
    testImplementation(libs.okhttp.mockwebserver)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.otel.sdk.testing)
    testImplementation(libs.robolectric)
    testImplementation(libs.roborazzi)
    testImplementation(libs.roborazzi.compose)
    testImplementation(libs.roborazzi.junit.rule)
    testImplementation(libs.androidx.test.ext.junit)
    testImplementation(platform(libs.androidx.compose.bom))
    testImplementation(libs.androidx.compose.ui.test.junit4)
    debugImplementation(libs.androidx.compose.ui.test.manifest)
}

configurations.all {
    resolutionStrategy.eachDependency {
        // OkHttp 5 publishes okhttp-jvm next to the Android artifact; Android needs okhttp.
        if (requested.group == "com.squareup.okhttp3" && requested.name == "okhttp-jvm") {
            useTarget("com.squareup.okhttp3:okhttp:${requested.version}")
            because("choosing okhttp over okhttp-jvm")
        }
    }
}
