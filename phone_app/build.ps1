# Build the ZILLERS phone app and put it into dist\ZILLERS-phone.apk.
#   powershell -NoProfile -ExecutionPolicy Bypass -File phone_app\build.ps1
# Needs Java 17 or newer and the Android SDK (both come with Android Studio). The app is signed with the Android key of
# this PC (.android\debug.keystore in your user folder): the phone only accepts an update that is signed with the same key.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Work = Join-Path $Root 'work\phone-build'
$Apk = Join-Path $Root 'dist\ZILLERS-phone.apk'

if (-not $env:ANDROID_HOME) { $env:ANDROID_HOME = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
if (-not (Test-Path (Join-Path $env:ANDROID_HOME 'platforms'))) { throw "The Android SDK is missing in $env:ANDROID_HOME" }
New-Item -ItemType Directory -Force -Path $Work, (Split-Path $Apk) | Out-Null
$env:TEMP = $env:TMP = $Work        # started from another app, Java may not open its connections in the usual folder

Push-Location $PSScriptRoot
try {
    & .\gradlew.bat testDebugUnitTest assembleRelease --no-daemon --console=plain -q
    if ($LASTEXITCODE) { throw 'the tests or the build failed' }

    # Libraries create the classes named in the manifest by that name. If the shrinker took away the constructor of one, the
    # app crashes as soon as it is opened. The tests run on unshrunk code and cannot notice.
    $Manifest = [IO.File]::ReadAllText((Resolve-Path 'app\build\intermediates\merged_manifest\release\*\AndroidManifest.xml'))
    $Class = ''
    $Lost = foreach ($Line in [IO.File]::ReadLines((Resolve-Path 'app\build\outputs\mapping\release\usage.txt'))) {
        if ($Line -notmatch '^\s') { $Class = $Line.TrimEnd(':') }
        elseif ($Line.Contains('void <init>()') -and $Manifest.Contains($Class + '"')) { $Class }
    }
    if ($Lost) { throw "the shrinker removed the constructor of $($Lost -join ' and '), see app\proguard-rules.pro" }
} finally {
    Pop-Location
}
Copy-Item (Join-Path $PSScriptRoot 'app\build\outputs\apk\release\app-release.apk') $Apk -Force
'{0} is ready ({1:N1} MB)' -f $Apk, ((Get-Item $Apk).Length / 1MB)
exit 0
