"""SoundBridge PC 端核心模块单元测试与端到端 UDP 集成测试。"""

from __future__ import annotations

import hashlib
import json
import math
import pathlib
import socket
import sys
import tempfile
import time
import types
import unittest
import urllib.request

import numpy as np

# 允许在无音频驱动的 CI/Linux 环境下独立运行核心逻辑测试
if "pyaudiowpatch" not in sys.modules:
    try:
        import pyaudiowpatch  # noqa: F401
    except ImportError:
        fake_pa = types.ModuleType("pyaudiowpatch")
        fake_pa.paInt16 = 8
        fake_pa.paContinue = 0
        fake_pa.paWASAPI = 13

        class _FakePyAudio:
            def terminate(self):
                pass

        fake_pa.PyAudio = _FakePyAudio
        sys.modules["pyaudiowpatch"] = fake_pa

PC_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(PC_ROOT) not in sys.path:
    sys.path.insert(0, str(PC_ROOT))

from soundbridge import audio as A  # noqa: E402
from soundbridge import autostart as AS  # noqa: E402
from soundbridge import config as C  # noqa: E402
from soundbridge import engine as E  # noqa: E402
from soundbridge import network as N  # noqa: E402
from soundbridge import protocol as P  # noqa: E402
from soundbridge import sys_audio as SA  # noqa: E402
from soundbridge import updater as U  # noqa: E402


class ProtocolTests(unittest.TestCase):
    def test_pack_unpack_roundtrip(self):
        pkt = P.pack(P.T_AUDIO, 0xFFFFFFFE, 123456789, b"\x01\x02\x03\x04", flags=1)
        self.assertEqual(len(pkt), P.HEADER_SIZE + 4)
        self.assertEqual(
            P.unpack(pkt),
            (P.T_AUDIO, 0xFFFFFFFE, 123456789, 1, b"\x01\x02\x03\x04"),
        )
        self.assertIsNone(P.unpack(b"XX" + pkt[2:]))
        self.assertIsNone(P.unpack(pkt[:-1]))


class JitterBufferTests(unittest.TestCase):
    @staticmethod
    def _frame(v: int) -> np.ndarray:
        return np.full((P.SAMPLES_PER_PACKET, 1), v, dtype=np.int16)

    def test_priming_reorder_skip_overflow_and_resync(self):
        jb = N.JitterBuffer(target_depth=4, max_depth=8)
        for s in (1, 2, 3):
            jb.push(s, self._frame(s))
        self.assertIsNone(jb.pop())
        jb.push(4, self._frame(4))
        self.assertEqual(jb.pop()[0, 0], 1)
        self.assertEqual(jb.pop()[0, 0], 2)

        # Out-of-order arrival
        jb.push(6, self._frame(6))
        jb.push(5, self._frame(5))
        for expected in (3, 4, 5, 6):
            self.assertEqual(jb.pop()[0, 0], expected)

        # Underrun re-enters priming
        self.assertIsNone(jb.pop())
        self.assertEqual(jb.underruns, 1)

        # Skip missing packet 7 once target_depth packets arrive
        for s in (8, 9, 10, 11):
            jb.push(s, self._frame(s))
        got = jb.pop()
        self.assertIsNotNone(got)
        self.assertEqual(got[0, 0], 8)

        # Overflow pulls depth back to target_depth
        for s in range(12, 18):
            jb.push(s, self._frame(s))
        self.assertEqual(jb.depth(), 4)

        # 32-bit unsigned wrap-around
        jb.reset()
        for s in (0xFFFFFFFE, 0xFFFFFFFF, 0, 1):
            jb.push(s, self._frame(s & 0xFF))
        self.assertEqual([jb.pop()[0, 0] for _ in range(4)], [0xFE, 0xFF, 0, 1])

        # Sender restart resync (large sequence jump)
        jb.reset()
        for s in (10000, 10001, 10002, 10003):
            jb.push(s, self._frame(1))
        self.assertIsNotNone(jb.pop())
        for s in (1, 2, 3, 4):
            jb.push(s, self._frame(42))
        resynced = jb.pop()
        self.assertIsNotNone(resynced)
        self.assertEqual(resynced[0, 0], 42)


class AudioDspTests(unittest.TestCase):
    def test_streaming_resampler_phase_continuity(self):
        for in_rate, out_rate in ((44100, 48000), (48000, 44100), (96000, 48000), (48000, 48000)):
            rs = A.StreamingResampler(in_rate, out_rate, 2)
            chunker = A.FrameChunker(P.SAMPLES_PER_PACKET, 2)
            freq = 440.0
            t = np.arange(in_rate, dtype=np.float64) / in_rate
            sine = (np.sin(2 * math.pi * freq * t) * 20000).astype(np.int16)
            stereo = np.stack((sine, -sine), axis=1)
            step = 441 if in_rate == 44100 else 480
            chunks = []
            for i in range(0, in_rate, step):
                chunks.extend(chunker.push(rs.process(stereo[i:i + step])))
            self.assertTrue(all(c.shape == (P.SAMPLES_PER_PACKET, 2) for c in chunks))
            full_out = np.vstack(chunks)
            self.assertLessEqual(abs(full_out.shape[0] - out_rate), P.SAMPLES_PER_PACKET)
            max_delta = 2 * math.pi * freq / out_rate * 20000 * 1.25
            diffs = np.abs(np.diff(full_out[:, 0].astype(np.int32)))
            self.assertLessEqual(diffs.max(), max_delta)

    def test_surround_downmix_gain_and_noise_gate(self):
        for ch in (1, 2, 4, 6, 8):
            arr = np.full((320, ch), 10000, dtype=np.int16)
            self.assertEqual(A.to_stereo(arr).shape, (320, 2))
            self.assertEqual(A.to_mono(arr).shape, (320, 1))

        loud = np.full((320, 2), 25000, dtype=np.int16)
        self.assertEqual(A.apply_gain(loud, 2.0).max(), 32767)
        self.assertEqual(A.apply_gain(loud, 0.0).max(), 0)

        ng = A.NoiseGate(threshold=0.05, hold_frames=2)
        quiet = np.full((320, 1), 200, dtype=np.int16)
        for _ in range(30):
            out_q = ng.process(quiet)
        self.assertLess(abs(int(out_q[-1, 0])), 30)
        speech = np.full((320, 1), 10000, dtype=np.int16)
        self.assertGreater(abs(int(ng.process(speech)[-1, 0])), 5000)

        tone = A.generate_test_tone(0.45, 48000, 2)
        self.assertEqual(tone.shape, (21600, 2))
        self.assertGreater(A.peak_level(tone), 0.2)


class UpdaterTests(unittest.TestCase):
    def test_version_comparison_and_github_release_parse(self):
        self.assertTrue(U.is_newer_version("0.3.1", "0.3.0"))
        self.assertFalse(U.is_newer_version("0.3.0", "0.3.0"))
        self.assertFalse(U.is_newer_version("0.2.9", "0.3.0"))

        apk = U.LocalApkInfo(pathlib.Path("SoundBridge-0.3.0.apk"), "0.3.0", 0, "abc", 100)
        self.assertFalse(U.is_apk_newer_for_phone(apk, "0.3.0", 3, phone_connected=True))
        self.assertTrue(U.is_apk_newer_for_phone(apk, "0.2.0", 2, phone_connected=False))
        self.assertTrue(U.is_apk_newer_for_phone(apk, "", 0, phone_connected=True))

        gh = U._parse_github_release({
            "tag_name": "v0.4.0",
            "body": "Release notes",
            "published_at": "2026-12-23T00:00:00Z",
            "assets": [
                {
                    "name": "SoundBridge-0.4.0.apk",
                    "browser_download_url": "https://example.com/SoundBridge-0.4.0.apk",
                    "size": 10000,
                    "digest": "sha256:deadbeef",
                },
                {
                    "name": "SoundBridge-pc-0.4.0.zip",
                    "browser_download_url": "https://example.com/SoundBridge-pc-0.4.0.zip",
                    "size": 2000,
                },
            ],
        })
        self.assertEqual(gh.version, "0.4.0")
        self.assertEqual(gh.android.sha256, "deadbeef")
        self.assertEqual(gh.pc.filename, "SoundBridge-pc-0.4.0.zip")

    def test_lan_apk_server_and_sha256_download(self):
        with tempfile.TemporaryDirectory() as td:
            apk_file = pathlib.Path(td) / "SoundBridge-0.3.0.apk"
            payload = b"PK\x03\x04test-apk-bytes" * 256
            apk_file.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()

            info = U.LocalApkInfo(apk_file, "0.3.0", 3, digest, len(payload), "notes")
            srv = U.LanApkServer()
            port = srv.set_apk(info)
            try:
                self.assertIsNotNone(port)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/info", timeout=3) as resp:
                    meta = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(meta["sha256"], digest)

                out = pathlib.Path(td) / "dl.apk"
                U.download_with_progress(f"http://127.0.0.1:{port}/apk", out, expected_sha256=digest)
                self.assertEqual(out.read_bytes(), payload)
            finally:
                srv.stop()


class EngineIntegrationTests(unittest.TestCase):
    def test_pairing_trust_sync_and_reconnect(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_file = pathlib.Path(td) / "config.json"
            eng = E.Engine(port=0, config_file=cfg_file)
            eng_port = eng.transport.sock.getsockname()[1]
            eng.port = eng_port
            pc_id_first = eng.pc_id
            eng.start()

            phone = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            phone.bind(("127.0.0.1", 0))
            phone.settimeout(1.5)

            def psend(mtype, obj=None, raw=b"", ts=0):
                body = json.dumps(obj).encode("utf-8") if obj is not None else raw
                phone.sendto(P.pack(mtype, 1, ts, body), ("127.0.0.1", eng_port))

            def precv_until(target_type, predicate=None, tries=25):
                for _ in range(tries):
                    data, _ = phone.recvfrom(2048)
                    m, _s, _ts, _fl, pl = P.unpack(data)
                    if m == target_type:
                        obj = json.loads(pl.decode("utf-8")) if pl else {}
                        if predicate is None or predicate(obj):
                            return obj
                return None

            try:
                # Phone initiates connect_req
                psend(P.T_CONTROL, {
                    "cmd": "connect_req",
                    "id": "ph001",
                    "name": "TestPhone",
                    "model": "TP1",
                    "bluetooth": True,
                    "role": P.ROLE_BOTH,
                })
                offer = precv_until(P.T_PAIR_OFFER)
                self.assertIsNotNone(offer)
                token = offer["new_token"]
                self.assertTrue(token)

                # Wrong code rejected
                psend(P.T_PAIR_ACCEPT, {"id": "ph001", "code": "000000"})
                time.sleep(0.05)
                self.assertEqual(eng.phones["ph001"].state, E.ST_PENDING)

                # Valid accept + trust
                psend(P.T_PAIR_ACCEPT, {
                    "id": "ph001",
                    "code": offer["code"],
                    "trusted": True,
                    "token": token,
                })
                time.sleep(0.1)
                self.assertEqual(eng.phones["ph001"].state, E.ST_CONNECTED)
                self.assertTrue(eng.is_trusted("ph001"))

                # Buffer preset sync
                eng.set_buffer_preset("low")
                cfg_pkt = precv_until(
                    P.T_CONTROL,
                    lambda o: o.get("cmd") == "config" and o.get("target_depth") == 2,
                )
                self.assertIsNotNone(cfg_pkt)

                # Reverse mute & role control from phone
                psend(P.T_CONTROL, {"cmd": "mute", "mic_muted": True, "speaker_muted": True})
                psend(P.T_CONTROL, {"cmd": "role", "role": P.ROLE_MIC})
                time.sleep(0.1)
                self.assertTrue(eng.mic_muted and eng.speaker_muted)
                self.assertEqual(eng.phones["ph001"].role, P.ROLE_MIC)

                # Restart engine and verify persistence + auto-reconnect trust token
                eng.stop()
                eng2 = E.Engine(port=0, config_file=cfg_file)
                eng2_port = eng2.transport.sock.getsockname()[1]
                eng2.port = eng2_port
                try:
                    self.assertEqual(eng2.pc_id, pc_id_first)
                    self.assertTrue(eng2.is_trusted("ph001"))
                    eng2.start()
                    phone.sendto(
                        P.pack(
                            P.T_HELLO_PHONE, 1, 0,
                            json.dumps({
                                "id": "ph001",
                                "name": "TestPhone",
                                "app_version": "0.3.0",
                                "app_version_code": 3,
                            }).encode("utf-8"),
                        ),
                        ("127.0.0.1", eng2_port),
                    )
                    offer2 = precv_until(P.T_PAIR_OFFER, tries=35)
                    self.assertIsNotNone(offer2)
                    self.assertEqual(offer2["trust_token"], token)
                finally:
                    eng2.stop()
            finally:
                eng.stop()
                phone.close()


class AddressRankingTests(unittest.TestCase):
    def test_prefers_physical_default_over_vpn_and_virtual(self) -> None:
        entries = [
            N.AddressEntry(
                ip="10.0.0.2",
                name="wg-office",
                description="WireGuard Tunnel #2",
                is_default=False,
                is_virtual=N._is_virtual_adapter("wg-office", "WireGuard Tunnel #2", "10.0.0.2"),
            ),
            N.AddressEntry(
                ip="10.1.0.2",
                name="wg-home",
                description="WireGuard Tunnel",
                is_default=False,
                is_virtual=N._is_virtual_adapter("wg-home", "WireGuard Tunnel", "10.1.0.2"),
            ),
            N.AddressEntry(
                ip="198.18.0.1",
                name="Meta",
                description="Meta Tunnel",
                is_default=False,
                is_virtual=N._is_virtual_adapter("Meta", "Meta Tunnel", "198.18.0.1"),
            ),
            N.AddressEntry(
                ip="192.168.42.10",
                name="以太网 2",
                description="Remote NDIS based Internet Sharing Device",
                is_default=False,
                is_virtual=N._is_virtual_adapter(
                    "以太网 2", "Remote NDIS based Internet Sharing Device", "192.168.42.10"
                ),
            ),
            N.AddressEntry(
                ip="192.168.1.50",
                name="WLAN",
                description="Realtek RTL8852BE WiFi 6",
                is_default=True,
                is_virtual=N._is_virtual_adapter("WLAN", "Realtek RTL8852BE WiFi 6", "192.168.1.50"),
            ),
        ]
        ranked = N.sort_address_entries(entries)
        self.assertEqual(ranked[0].ip, "192.168.1.50")
        self.assertEqual(ranked[1].ip, "192.168.42.10")
        self.assertFalse(ranked[1].is_virtual)
        self.assertTrue(all(e.is_virtual for e in ranked[2:]))


class AutoSwitchSystemMicTests(unittest.TestCase):
    def test_match_virtual_capture_endpoint(self) -> None:
        eps = [
            SA.CaptureEndpoint(id="realtek", name="麦克风阵列 (Realtek(R) Audio)"),
            SA.CaptureEndpoint(id="cable-out", name="CABLE Output (VB-Audio Virtual Cable)"),
            SA.CaptureEndpoint(id="womic", name="麦克风 (WO Mic Device)"),
        ]
        self.assertEqual(
            SA.match_virtual_capture_endpoint("CABLE Input (VB-Audio Virtual Cable)", eps),
            eps[1],
        )
        self.assertIsNone(SA.match_virtual_capture_endpoint("扬声器 (Realtek(R) Audio)", eps))

    def test_engine_switches_and_restores_default_mic(self) -> None:
        from unittest import mock

        eps = [
            SA.CaptureEndpoint(id="realtek", name="麦克风阵列 (Realtek(R) Audio)"),
            SA.CaptureEndpoint(id="cable-out", name="CABLE Output (VB-Audio Virtual Cable)"),
        ]
        state = {0: "realtek", 1: "realtek", 2: "realtek"}
        events = []

        def fake_set(dev_id: str, role=None) -> bool:
            if role is None:
                for k in (0, 1, 2):
                    state[k] = dev_id
            else:
                state[role] = dev_id
            return True

        with tempfile.TemporaryDirectory() as td:
            cfg_path = pathlib.Path(td) / "config.json"
            with mock.patch.object(SA, "list_capture_endpoints", return_value=eps), \
                 mock.patch.object(SA, "get_default_capture_endpoints", side_effect=lambda: dict(state)), \
                 mock.patch.object(SA, "set_default_capture_endpoint", side_effect=fake_set):
                eng = E.Engine(port=0, config_file=cfg_path)
                eng.on_event = lambda k, d: events.append((k, d))
                eng.mic_output_device = A.DeviceInfo(
                    index=1, name="CABLE Input (VB-Audio Virtual Cable)",
                    channels=2, sample_rate=48000, loopback=False,
                )
                eng._running = True
                eng.phones["p1"] = E.PhoneDevice(
                    id="p1", name="Phone", addr=("127.0.0.1", 47120),
                    state=E.ST_CONNECTED, role=P.ROLE_MIC,
                )
                try:
                    eng._sync_system_default_mic()
                    self.assertEqual(state, {0: "cable-out", 1: "cable-out", 2: "cable-out"})
                    self.assertEqual(events[-1], ("sys_mic_changed", {"mode": "switched", "name": eps[1].name}))

                    # 切回仅音响角色时自动恢复原默认麦克风。
                    eng.phones["p1"].role = P.ROLE_SPEAKER
                    eng._sync_system_default_mic()
                    self.assertEqual(state, {0: "realtek", 1: "realtek", 2: "realtek"})
                    self.assertEqual(events[-1], ("sys_mic_changed", {"mode": "restored", "name": eps[0].name}))
                    self.assertEqual(eng._saved_default_capture_ids, {})

                    # 若用户原本已设为 CABLE Output，则不接管也不误改回。
                    state.update({0: "cable-out", 1: "cable-out", 2: "cable-out"})
                    eng.phones["p1"].role = P.ROLE_MIC
                    eng._sync_system_default_mic()
                    self.assertEqual(eng._saved_default_capture_ids, {})
                    eng.phones["p1"].role = P.ROLE_SPEAKER
                    eng._sync_system_default_mic()
                    self.assertEqual(state, {0: "cable-out", 1: "cable-out", 2: "cable-out"})
                finally:
                    eng.stop()


class AutoStartTests(unittest.TestCase):
    def test_build_launch_command_uses_pythonw_and_autostart_flag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            py = root / "python.exe"
            pyw = root / "pythonw.exe"
            launcher = root / "launcher.pyw"
            py.write_bytes(b"")
            pyw.write_bytes(b"")
            launcher.write_bytes(b"")
            cmd = AS.build_launch_command(launcher_path=launcher, executable=py, hidden=True)
            self.assertEqual(cmd, f'"{pyw}" "{launcher}" {AS.AUTOSTART_FLAG}')
            cmd_visible = AS.build_launch_command(launcher_path=launcher, executable=py, hidden=False)
            self.assertEqual(cmd_visible, f'"{pyw}" "{launcher}"')

    def test_sync_auto_start_and_default_config(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            cfg = C.load_config(pathlib.Path(td) / "config.json")
            self.assertTrue(cfg["auto_start"])

        with mock.patch.object(AS, "get_auto_start_command", return_value=None), \
             mock.patch.object(AS, "set_auto_start", return_value=True) as mock_set:
            self.assertTrue(AS.sync_auto_start(True, command='"pyw" "launcher.pyw" --autostart'))
            mock_set.assert_called_once_with(True, '"pyw" "launcher.pyw" --autostart', AS.APP_VALUE_NAME)

        with mock.patch.object(AS, "get_auto_start_command", return_value='"pyw" "launcher.pyw" --autostart'), \
             mock.patch.object(AS, "set_auto_start", return_value=True) as mock_set:
            self.assertTrue(AS.sync_auto_start(True, command='"pyw" "launcher.pyw" --autostart'))
            mock_set.assert_not_called()

        with mock.patch.object(AS, "get_auto_start_command", return_value='"old" "launcher.pyw"'), \
             mock.patch.object(AS, "set_auto_start", return_value=True) as mock_set:
            self.assertTrue(AS.sync_auto_start(False))
            mock_set.assert_called_once_with(False, name=AS.APP_VALUE_NAME)


if __name__ == "__main__":
    unittest.main()
