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
        versionCode = 21
        versionName = "1.0.19"
        // 令牌由用户在 App 设置页填写；如需内置可在本地 gradle.properties 加 bydkz.token（不要提交）
        buildConfigField("String", "API_TOKEN", "\"\"")
    }


    buildTypes {
        release {
            isMinifyEnabled = false
            isShrinkResources = false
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
