param([string]$Channel, [string]$Version, [string]$Architecture, [string]$Cpu)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$bootstrap = 'f04999d50642bde145c05b556df6b8f413b039ba'
$installer = Join-Path $env:RUNNER_TEMP 'ponyup-init.ps1'
Invoke-WebRequest "https://raw.githubusercontent.com/ponylang/ponyup/$bootstrap/ponyup-init.ps1" -OutFile $installer
& $installer -SetPath $false
$env:PATH = "$env:LOCALAPPDATA\ponyup\bin;$env:PATH"
ponyup update ponyc $Channel $Version
ponyc --version

$deps = Join-Path $env:RUNNER_TEMP "listener-deps/$Architecture-windows"
if (Test-Path -LiteralPath build/package) {
  Remove-Item -LiteralPath build/package -Recurse -Force
}
New-Item -Type Directory -Force build/native, build/package | Out-Null
$sources = (Get-ChildItem native/*.c).FullName
cl /nologo /std:c11 /O2 /MD /D_CRT_SECURE_NO_WARNINGS "/I$deps/include" "/I$deps/include/libxml2" /c $sources /Fobuild/native/
lib /nologo /out:build/zml.lib ($sources | ForEach-Object { "build/native/$([IO.Path]::GetFileNameWithoutExtension($_)).obj" })

# Match vcpkg import libraries to the names in Pony's link directives.
foreach ($library in 'curl','ssl','crypto','xml2') {
  $import = @("$deps/lib/$library.lib", "$deps/lib/lib$library.lib") | Where-Object { Test-Path $_ } | Select-Object -First 1
  if (!$import) { throw "Missing $library import library in $deps/lib" }
  Copy-Item $import "build/$library.lib"
}
$major = (Select-String '^#\s*define\s+OPENSSL_VERSION_MAJOR\s+(\d+)' "$deps/include/openssl/opensslv.h").Matches.Groups[1].Value
$flags = @("-Dopenssl_$major.0.x", "--cpu=$Cpu", "-L", "$PWD/build")
ponyc @flags -o build -b listener-tests listener
$env:PATH = "$deps/bin;$env:PATH"
& ./build/listener-tests.exe
ponyc @flags -o build/package -b zulip-mention-listener cmd
mt.exe -nologo -manifest windows/utf8.manifest "-outputresource:build/package/zulip-mention-listener.exe;#1"
cl /nologo /W4 /WX /O2 /MT launch/windows.c /Fobuild/entry.obj /Febuild/package/zulip-codex.exe
cl /nologo /W4 /WX /O2 /MT tests/windows_fixture.c /Fobuild/fixture.obj /Febuild/fixture.exe
Copy-Item build/package/zulip-codex.exe build/package/zulip-agy.exe
Copy-Item build/package/zulip-codex.exe build/package/zulip-enroll.exe
$machine = if ($Architecture -eq 'arm64') { 'AA64' } else { '8664' }
if (!(dumpbin /headers build/package/zulip-mention-listener.exe | Select-String "^\s*$machine machine")) {
  throw "Unexpected executable architecture for $Architecture"
}
$crt = (Get-Item "$env:VCToolsRedistDir/$Architecture/Microsoft.VC*.CRT").FullName
$deploy = Join-Path $env:VCPKG_INSTALLATION_ROOT 'scripts/buildsystems/msbuild/applocal.ps1'
foreach ($exe in Get-ChildItem build/package/*.exe) {
  & $deploy -targetBinary $exe.FullName -installedDir "$deps/bin"
  & $deploy -targetBinary $exe.FullName -installedDir $crt
}
