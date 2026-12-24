# Google's QR scanner creates these classes by name. Its own rule keeps the classes, but since version 9 the Android Gradle
# Plugin no longer keeps their constructors with them. Without this rule the app crashes when it is opened unpaired.
-keep class * implements com.google.firebase.components.ComponentRegistrar { <init>(); }
