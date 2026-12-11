plugins {
    // AGP 9 bringt Kotlin mit; das separate Kotlin-Android-Plugin entfällt.
    id("com.android.application") version "9.0.1" apply false
    id("com.google.gms.google-services") version "4.4.2" apply false
    // Compose-Compiler passend zum Kotlin, das AGP 9 mitbringt (2.2.10)
    id("org.jetbrains.kotlin.plugin.compose") version "2.2.10" apply false
}
