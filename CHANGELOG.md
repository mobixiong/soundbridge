# Changelog

All notable changes to **SoundBridge** will be documented in this file.

## [0.3.0] - 2026-12-23

### Added
- **Dual-channel auto-update**:
  - Supports both static `latest.json` hosting and GitHub Releases API, with SHA-256 verification and silent PC self-restart.
  - Built-in **LAN direct APK push**: when a PC holds a newer APK than a connected phone, the phone can download and install it directly over LAN in ~1 second.
- **Zero-CMD Windows launcher & desktop shortcut**: `pc/launcher.pyw` + `pc/create_shortcut.ps1` launch via `pythonw.exe` without flashing any console window.
- **Unified brand identity**: new multi-resolution `.ico` (16–256px), Windows taskbar `AppUserModelID`, Android adaptive gradient icon (`ic_launcher` / `ic_launcher_round`), and monochrome status-bar notification icon (`ic_stat_soundbridge`).
- **One-click release automation**: `release.ps1` + `release.example.json` with separated private release signing (`signing.properties` / `release.local.json`).
- **Automated unit tests & GitHub Actions CI**: `pc/tests/test_soundbridge.py` and `.github/workflows/ci.yml`.

## [0.2.0] - 2026-12-22

### Added
- **Config persistence & trusted devices**: remember audio devices, volume/gain/noise-gate, latency preset, and trusted device tokens for zero-prompt reconnection.
- **Manual IP discovery & phone-initiated pairing**: bypass broadcast-restricted Wi-Fi networks from either side; tap a PC on Android to connect directly.
- **Reverse controls & DSP**: PC/Android synchronized mute & role switching, 0–150% speaker volume, 0–200% mic gain, smooth-envelope noise gate, test tone generator, and 3 latency presets (`~13ms` / `~27ms` / `~53ms`).
- **System tray & Windows Firewall helper**: minimize to tray with live status icon and quick mute/disconnect menu; one-click UDP 47120 firewall allow rule.
- **Android audio focus & mic modes**: auto-pause PC audio during phone calls or other media playback; switch between Raw (`VOICE_RECOGNITION`) and Voice Noise-Reduction (`VOICE_COMMUNICATION`); live output route badge.

### Fixed
- Eliminated Android main-thread `NetworkOnMainThreadException` silently dropping accept/reject/bye UDP packets.
- Fixed WASAPI loopback permanent blocking on silence using callback-driven audio capture.
- Replaced per-packet resampling with phase-continuous `StreamingResampler` + `FrameChunker` and added 5.1/7.1 surround downmix.
- Fixed jitter buffer priming, overflow recovery, 32-bit sequence wrap-around, and sender-restart resync on both PC and Android.
- Added two-phase audio thread teardown, `AudioTrack`/`AudioRecord` auto-recovery on Bluetooth route changes, and `WifiLock` for screen-off stability.

## [0.1.0] - 2026-12-22

- Initial prototype with single-port UDP 47120 discovery, 6-digit pairing, and raw 48 kHz 16-bit PCM streaming between Windows and Android.
