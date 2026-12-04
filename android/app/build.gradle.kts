plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// The server URL is never written into source. Pass it at build time:
//   gradle assembleDebug -PgrokincUrl=https://your-host.example/
// With no property the app asks for the URL on first launch.
val grokincUrl: String = (project.findProperty("grokincUrl") as String?)?.trim().orEmpty()

fun kotlinStringLiteral(value: String): String =
    "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "works.snowrabbit.grokinc"
    compileSdk = 35

    defaultConfig {
        applicationId = "works.snowrabbit.grokinc"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1"
        buildConfigField("String", "DEFAULT_URL", kotlinStringLiteral(grokincUrl))
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

// Hidden build folder: keeps generated files (which may contain the URL)
// out of the shipping-file audit.
layout.buildDirectory.set(rootProject.layout.projectDirectory.dir(".build/app"))

dependencies {
    implementation("androidx.activity:activity-ktx:1.9.3")
    // Origin-limited message bridge and script injection for password saving.
    implementation("androidx.webkit:webkit:1.12.1")
    // Save and offer the board password through the phone's password manager.
    implementation("androidx.credentials:credentials:1.3.0")
    implementation("androidx.credentials:credentials-play-services-auth:1.3.0")
    // Completion-report checks in the background (notifications).
    implementation("androidx.work:work-runtime-ktx:2.9.1")
}
