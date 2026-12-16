plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Release signing from environment variables (set by CI from repository secrets).
// Without them the release build is left unsigned and only the debug build is installable.
val keystoreFile: String? = System.getenv("SIGNING_KEYSTORE_FILE")

android {
    namespace = "io.github.difeid.zepplifetakeout"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.difeid.zepplifetakeout"
        minSdk = 26
        targetSdk = 35
        // Raise both before each release; a new APK installs over an older one
        // only if its versionCode is higher.
        versionCode = 1
        versionName = "1.0"
    }

    signingConfigs {
        if (keystoreFile != null) {
            create("release") {
                storeFile = file(keystoreFile)
                storePassword = System.getenv("SIGNING_STORE_PASSWORD")
                keyAlias = System.getenv("SIGNING_KEY_ALIAS")
                keyPassword = System.getenv("SIGNING_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            if (keystoreFile != null) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    implementation("androidx.health.connect:connect-client:1.1.0")
    implementation("androidx.activity:activity-ktx:1.9.3")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
}
