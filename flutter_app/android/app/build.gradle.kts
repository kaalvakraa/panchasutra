// Panchasutra for Android: the Flutter screens of the desktop app plus the same Python engine, which Chaquopy runs
// inside the app (engine.py, ps/, lab/, sm/, sx/ and web/ from the repository root, unchanged).
//
// Before building, pack the engine once (CI does this):  python3 tools/android/pack_engine.py
// That writes src/main/python/pboot/engine.zip, which the app unpacks into its own storage on first start.
import java.util.Properties

plugins {
    id("com.android.application")
    id("com.chaquo.python")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

// Which processor types the APK carries: phones are arm64-v8a, the Android emulator on a PC is x86_64.
// -Pps.abis=arm64-v8a builds a smaller APK for phones only. Separate several with + (flutter build splits its -P
// values at commas): -Pps.abis=arm64-v8a+x86_64
val psAbis: List<String> =
    ((project.findProperty("ps.abis") as String?) ?: "arm64-v8a+x86_64").split(Regex("[+,; ]")).map { it.trim() }.filter { it.isNotEmpty() }

// Signing: your own key when android/key.properties is present (see android/README.md); otherwise the sideload key
// kept in this folder, so every build installs over the last one.
val keyProps = Properties().apply {
    val f = rootProject.file("key.properties")
    if (f.exists()) f.inputStream().use { load(it) }
}

android {
    namespace = "com.kaalvakra.panchasutra"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "com.kaalvakra.panchasutra"
        minSdk = maxOf(26, flutter.minSdkVersion)
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
        ndk {
            abiFilters.clear()
            abiFilters.addAll(psAbis)
        }
    }

    signingConfigs {
        create("release") {
            if (keyProps.getProperty("storeFile") != null) {
                storeFile = rootProject.file(keyProps.getProperty("storeFile"))
                storePassword = keyProps.getProperty("storePassword")
                keyAlias = keyProps.getProperty("keyAlias")
                keyPassword = keyProps.getProperty("keyPassword")
            } else {
                storeFile = file("sideload.p12")
                storePassword = "panchasutra"
                keyAlias = "panchasutra"
                keyPassword = "panchasutra"
                storeType = "PKCS12"
            }
        }
    }

    buildTypes {
        release {
            signingConfig = signingConfigs.getByName("release")
            // Python code is found by name at run time, so nothing is shrunk or renamed
            isMinifyEnabled = false
            isShrinkResources = false
        }
        getByName("debug") {
            signingConfig = signingConfigs.getByName("release")
        }
    }
}

chaquopy {
    defaultConfig {
        version = "3.12"
        pip {
            // the engine's requirements.txt
            install("numpy")
            install("pandas")
            install("tzdata")
            install("websocket-client")
        }
        // the start-up package reads engine.zip from its own folder
        extractPackages("pboot")
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
}

val engineZip = file("src/main/python/pboot/engine.zip")
tasks.matching { it.name == "preBuild" }.configureEach {
    doFirst {
        if (!engineZip.exists()) {
            throw GradleException("The engine is not packed yet. From the repository root run: python3 tools/android/pack_engine.py")
        }
    }
}
