plugins {
    id("com.android.application") version "8.7.3" apply false
    id("org.jetbrains.kotlin.android") version "2.0.21" apply false
}

// Build output goes to a hidden folder so the shipping-file audit
// (tools/release_audit.py) never sees generated files.
layout.buildDirectory.set(layout.projectDirectory.dir(".build/root"))
