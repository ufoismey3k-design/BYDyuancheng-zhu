plugins {
    id("com.android.application")
}

android {
    namespace = "com.zhugd.bydkz"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.zhugd.bydkz"
        minSdk = 26
        targetSdk = 34
        versionCode = 24
        versionName = "1.0.22"
        val apiToken = (project.findProperty("bydkz.token") as String?) ?: ""
        buildConfigField("String", "API_TOKEN", "\"$apiToken\"")
    }

    signingConfigs {
        create("release") {
            storeFile = rootProject.file("keystore/bydsign.jks")
            storePassword = "bydsign2026"
            keyAlias = "bydsign"
            keyPassword = "bydsign2026"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            isShrinkResources = false
            signingConfig = signingConfigs.getByName("release")
        }
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    lint {
        abortOnError = false
        checkReleaseBuilds = false
    }
}

dependencies {
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("com.google.android.material:material:1.12.0")
    implementation("androidx.core:core:1.13.1")
}
