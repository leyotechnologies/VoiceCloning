"""Command-line interface (`voxora`) for serving, diagnostics, profiles, cloning, and watermark checks."""

from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence

_SRC_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SRC_DIR.parent
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from voxora_client import DEFAULT_BASE_URL, VoxoraClient, VoxoraClientError  # noqa: E402


def _make_client(args: argparse.Namespace) -> VoxoraClient:
    return VoxoraClient(base_url=args.url, api_key=args.api_key)


def _emit(args: argparse.Namespace, payload: Any, human_lines: Optional[List[str]] = None) -> None:
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    if human_lines is not None:
        for line in human_lines:
            print(line)
        return
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def _parse_scope_arg(raw: str) -> List[str]:
    text = raw.strip()
    if text.startswith("["):
        parsed = json.loads(text)
        if not isinstance(parsed, list):
            raise ValueError("--scope JSON must be a list of strings")
        return [str(x).strip() for x in parsed if str(x).strip()]
    return [part.strip() for part in text.split(",") if part.strip()]


def _validate_master_key_env() -> Dict[str, Any]:
    raw = os.getenv("VOXORA_MASTER_KEY", "").strip()
    if not raw:
        return {"configured": False, "valid_aes256": False}
    try:
        decoded = base64.b64decode(raw, validate=True)
        return {"configured": True, "valid_aes256": len(decoded) == 32}
    except Exception:
        return {"configured": True, "valid_aes256": False}


def collect_doctor_report() -> Dict[str, Any]:
    """Inspect local Python, package, GPU, binary, and environment readiness."""
    py_ok = sys.version_info >= (3, 11)
    core_modules = [
        "fastapi",
        "uvicorn",
        "httpx",
        "websockets",
        "pydantic",
        "soundfile",
        "numpy",
        "cryptography",
        "torch",
        "torchaudio",
    ]
    optional_modules = ["omnivoice", "transformers", "librosa", "pydub", "jiwer"]

    packages: Dict[str, bool] = {
        mod: importlib.util.find_spec(mod) is not None for mod in core_modules
    }
    optional_packages: Dict[str, bool] = {
        mod: importlib.util.find_spec(mod) is not None for mod in optional_modules
    }

    gpu_info: Dict[str, Any] = {
        "cuda_available": False,
        "device_name": None,
        "free_vram_gb": None,
        "total_vram_gb": None,
    }
    if packages["torch"]:
        try:
            import torch

            if torch.cuda.is_available():
                free_b, total_b = torch.cuda.mem_get_info()
                gpu_info = {
                    "cuda_available": True,
                    "device_name": torch.cuda.get_device_name(0),
                    "free_vram_gb": round(free_b / 1024**3, 3),
                    "total_vram_gb": round(total_b / 1024**3, 3),
                }
        except Exception as exc:
            gpu_info["error"] = str(exc)

    ffmpeg_path = shutil.which("ffmpeg")
    master_key_status = _validate_master_key_env()
    storage_dir = Path(os.getenv("VOXORA_STORAGE_DIR", str(_REPO_ROOT / "storage")))
    model_dir = Path(os.getenv("VOXORA_MODEL_DIR", str(_REPO_ROOT / "models" / "OmniVoice")))

    core_ok = py_ok and all(packages.values())
    strict_ok = (
        core_ok
        and master_key_status["valid_aes256"]
        and bool(ffmpeg_path)
        and model_dir.exists()
    )

    return {
        "ok": core_ok,
        "strict_ok": strict_ok,
        "python": {
            "version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            "executable": sys.executable,
            "supported": py_ok,
        },
        "packages": packages,
        "optional_packages": optional_packages,
        "binaries": {"ffmpeg": ffmpeg_path},
        "gpu": gpu_info,
        "environment": {
            "voxora_env": os.getenv("VOXORA_ENV", "development"),
            "master_key_configured": master_key_status["configured"],
            "master_key_valid_aes256": master_key_status["valid_aes256"],
            "api_keys_configured": bool(os.getenv("VOXORA_API_KEYS", "").strip()),
            "gemini_api_key_configured": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        },
        "paths": {
            "storage_dir": str(storage_dir),
            "storage_exists": storage_dir.exists(),
            "model_dir": str(model_dir),
            "model_exists": model_dir.exists(),
        },
    }


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn
    from api.security import validate_single_worker_config

    if args.workers is not None and int(args.workers) < 1:
        raise ValueError("--workers must be >= 1")
    validate_single_worker_config(args.workers)

    if args.preload:
        os.environ["VOXORA_PRELOAD_MODEL"] = "1"
    uvicorn.run(
        "api.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        workers=args.workers,
        app_dir=str(_SRC_DIR),
    )
    return 0


def _cmd_keygen(args: argparse.Namespace) -> int:
    keys = [base64.b64encode(secrets.token_bytes(32)).decode("ascii") for _ in range(args.count)]
    if getattr(args, "json", False):
        _emit(args, {"keys": keys})
        return 0
    for key in keys:
        if args.raw:
            print(key)
        else:
            print(f"VOXORA_MASTER_KEY={key}")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    report = collect_doctor_report()
    missing_core = [name for name, ok in report["packages"].items() if not ok]
    lines = [
        "VOXORA Doctor Report",
        f"  Python: {report['python']['version']} ({'OK' if report['python']['supported'] else 'UNSUPPORTED <3.11'})",
        f"  Core packages: {'all installed' if not missing_core else 'MISSING ' + ', '.join(missing_core)}",
        f"  ffmpeg: {report['binaries']['ffmpeg'] or 'not found (MP3/Opus export disabled)'}",
        f"  CUDA GPU: {report['gpu']['device_name'] if report['gpu']['cuda_available'] else 'unavailable (CPU/mock mode)'}",
        f"  VOXORA_MASTER_KEY: {'valid AES-256' if report['environment']['master_key_valid_aes256'] else ('invalid' if report['environment']['master_key_configured'] else 'not set')}",
        f"  VOXORA_API_KEYS: {'configured' if report['environment']['api_keys_configured'] else 'not set (open dev mode)'}",
        f"  Model dir ({report['paths']['model_dir']}): {'found' if report['paths']['model_exists'] else 'not found'}",
    ]
    _emit(args, report, lines)
    passed = report["strict_ok"] if args.strict else report["ok"]
    return 0 if passed else 1


def _cmd_health(args: argparse.Namespace) -> int:
    with _make_client(args) as client:
        health_data = client.health()
        if args.ready:
            ready_data = client.ready(raise_on_not_ready=False)
            combined = {"health": health_data, "ready": ready_data}
            is_ready = bool(ready_data.get("ready"))
            lines = [
                f"Health: {health_data.get('status', 'unknown')} ({health_data.get('service', 'VOXORA')})",
                f"Ready:  {ready_data.get('status', 'unknown')} (ready={is_ready})",
            ]
            for issue in ready_data.get("issues") or []:
                lines.append(f"  Issue: {issue}")
            _emit(args, combined, lines)
            return 0 if health_data.get("status") == "healthy" and is_ready else 1

        lines = [
            f"Status:  {health_data.get('status', 'unknown')}",
            f"Service: {health_data.get('service', 'VOXORA')} v{health_data.get('version', '?')}",
        ]
        _emit(args, health_data, lines)
        return 0 if health_data.get("status") == "healthy" else 1


def _cmd_profile_list(args: argparse.Namespace) -> int:
    with _make_client(args) as client:
        profiles = client.list_profiles(q=args.query)
    lines = [f"Found {len(profiles)} profile(s):"]
    for p in profiles:
        lines.append(
            f"  - {p.get('profile_id')} | {p.get('name')} | status={p.get('status')} | consent={p.get('consent_status')}"
        )
    _emit(args, {"profiles": profiles}, lines)
    return 0


def _cmd_profile_create(args: argparse.Namespace) -> int:
    scope_list = _parse_scope_arg(args.scope)
    with _make_client(args) as client:
        meta = client.create_profile(
            args.file,
            args.name,
            subject_type=args.subject_type,
            statement_version=args.statement_version,
            scope=scope_list,
            notes=args.notes,
            profile_id=args.profile_id,
            reference_text=args.reference_text,
        )
    lines = [
        f"Created profile: {meta.get('profile_id')}",
        f"  Name:   {meta.get('name')}",
        f"  Status: {meta.get('status')} (consent={meta.get('consent_status')})",
    ]
    _emit(args, meta, lines)
    return 0


def _cmd_profile_get(args: argparse.Namespace) -> int:
    with _make_client(args) as client:
        meta = client.get_profile(args.profile_id)
    lines = [
        f"Profile: {meta.get('profile_id')}",
        f"  Name:    {meta.get('name')}",
        f"  Status:  {meta.get('status')} (consent={meta.get('consent_status')})",
        f"  Active:  {meta.get('is_primary_active')}",
    ]
    _emit(args, meta, lines)
    return 0


def _cmd_profile_update(args: argparse.Namespace) -> int:
    if args.name is None and args.active is None:
        raise ValueError("Provide at least one of --name, --active, or --inactive")
    with _make_client(args) as client:
        meta = client.update_profile(
            args.profile_id,
            name=args.name,
            is_primary_active=args.active,
        )
    lines = [
        f"Updated profile: {meta.get('profile_id')}",
        f"  Name:   {meta.get('name')}",
        f"  Active: {meta.get('is_primary_active')}",
    ]
    _emit(args, meta, lines)
    return 0


def _cmd_profile_export(args: argparse.Namespace) -> int:
    with _make_client(args) as client:
        data = client.export_profile(args.profile_id)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [
        f"Exported profile {args.profile_id} (sha256={data.get('export_sha256', 'n/a')})"
        + (f" -> {args.out}" if args.out else "")
    ]
    _emit(args, data, lines)
    return 0


def _cmd_profile_revoke(args: argparse.Namespace) -> int:
    with _make_client(args) as client:
        meta = client.revoke_profile(args.profile_id)
    lines = [f"Revoked profile {meta.get('profile_id')}: status={meta.get('status')}"]
    _emit(args, meta, lines)
    return 0


def _cmd_profile_delete(args: argparse.Namespace) -> int:
    with _make_client(args) as client:
        res = client.delete_profile(args.profile_id)
    receipt = res.get("deletion_receipt") or {}
    lines = [
        f"Deleted profile {res.get('profile_id')}: status={res.get('status')}",
        f"  Receipt SHA-256: {receipt.get('receipt_sha256', 'n/a')}",
    ]
    _emit(args, res, lines)
    return 0


def _cmd_profile_consent_challenge(args: argparse.Namespace) -> int:
    with _make_client(args) as client:
        res = client.consent_challenge(subject_name=args.name, profile_id=args.profile_id)
    lines = [
        f"Challenge ID: {res.get('challenge_id')}",
        f"Phrase:       {res.get('phrase')}",
    ]
    _emit(args, res, lines)
    return 0


def _cmd_profile_verify_consent(args: argparse.Namespace) -> int:
    with _make_client(args) as client:
        res = client.verify_consent(
            args.profile_id,
            args.file,
            args.phrase,
            challenge_id=args.challenge_id,
            language=args.language,
        )
    passed = bool(res.get("passed"))
    lines = [
        f"Consent verification: {'PASSED' if passed else 'FAILED'}",
        f"  Similarity: {res.get('speaker_similarity')} (threshold={res.get('threshold')})",
        f"  CER:        {res.get('cer')}",
    ]
    _emit(args, res, lines)
    return 0 if passed else 1


def _stitch_stream_chunks(chunks: List[bytes], fmt: str) -> bytes:
    if len(chunks) == 1:
        return chunks[0]
    if fmt == "wav":
        try:
            from engine.provider.streaming import crossfade_wav_chunks

            return crossfade_wav_chunks(chunks, crossfade_ms=40.0)
        except Exception:
            pass
    return b"".join(chunks)


def _cmd_clone(args: argparse.Namespace) -> int:
    params: Dict[str, Any] = {}
    if args.language:
        params["language"] = args.language
    if args.speed is not None:
        params["speed_ratio"] = args.speed
    if args.emotion:
        params["emotion"] = args.emotion
    if args.auto_sentiment:
        params["auto_sentiment"] = True
    if args.normalize_text:
        params["normalize_text"] = True
    if args.normalize_loudness:
        params["normalize_loudness"] = True
    if args.format and args.format != "wav":
        params["format"] = args.format
    if args.no_watermark:
        params["watermark"] = False

    use_long = args.long or any(
        k in params
        for k in (
            "language",
            "speed_ratio",
            "emotion",
            "auto_sentiment",
            "normalize_text",
            "normalize_loudness",
            "format",
        )
    )

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with _make_client(args) as client:
        if args.stream:
            chunks = list(client.synthesize_stream(args.text, args.profile, params=params or None))
            if not chunks:
                raise RuntimeError("Streaming synthesis returned zero audio chunks.")
            audio_bytes = _stitch_stream_chunks(
                [c.audio_bytes for c in chunks], fmt=chunks[0].format
            )
            out_path.write_bytes(audio_bytes)
            payload = {
                "out": str(out_path),
                "bytes": len(audio_bytes),
                "chunks": len(chunks),
                "media_type": chunks[0].media_type,
                "provenance": chunks[-1].provenance,
            }
            lines = [
                f"Saved streamed audio ({len(chunks)} chunks, {len(audio_bytes)} bytes) -> {out_path}"
            ]
            _emit(args, payload, lines)
            return 0

        result = client.synthesize(
            args.text, args.profile, params=params or None, long=use_long
        )
        result.save(out_path)
        payload = {
            "out": str(out_path),
            "bytes": len(result.audio_bytes),
            "media_type": result.media_type,
            "provenance": result.provenance,
        }
        lines = [
            f"Saved cloned audio ({len(result.audio_bytes)} bytes, {result.media_type}) -> {out_path}"
        ]
        if result.provenance:
            lines.append(f"  Watermark sig: {result.provenance.get('sig')}")
        _emit(args, payload, lines)
        return 0


def _cmd_batch(args: argparse.Namespace) -> int:
    lines_input: List[str] = list(args.lines or [])
    if args.input_file:
        file_lines = [
            line.strip()
            for line in Path(args.input_file).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        lines_input.extend(file_lines)
    if not lines_input:
        raise ValueError("Provide --lines or --input-file with at least one line.")

    params: Dict[str, Any] = {}
    if args.language:
        params["language"] = args.language
    if args.speed is not None:
        params["speed_ratio"] = args.speed
    if args.normalize_loudness:
        params["normalize_loudness"] = True
    if args.format:
        params["format"] = args.format

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = {"wav": "wav", "ulaw_8k": "wav", "mp3": "mp3", "opus": "ogg"}.get(args.format, "wav")

    with _make_client(args) as client:
        res = client.synthesize_batch(args.profile, lines=lines_input, params=params or None)

    saved_files: List[str] = []
    for item in res.get("results", []):
        idx = int(item.get("index", len(saved_files)))
        raw = base64.b64decode(item["audio_base64"])
        target = out_dir / f"line_{idx:03d}.{ext}"
        target.write_bytes(raw)
        saved_files.append(str(target))

    summary = {
        "count": res.get("count", len(saved_files)),
        "total_duration_s": res.get("total_duration_s"),
        "files": saved_files,
    }
    human = [f"Batch synthesized {summary['count']} clip(s) into {out_dir}"]
    _emit(args, summary, human)
    return 0


def _cmd_rewrite(args: argparse.Namespace) -> int:
    with _make_client(args) as client:
        res = client.rewrite_text(
            args.text, target_language=args.language, register=args.register
        )
    _emit(args, res, [res.get("rewritten_text", "")])
    return 0


def _cmd_watermark_check(args: argparse.Namespace) -> int:
    target = args.file_flag or args.file
    if not target:
        raise ValueError("Provide an audio file path (positional or --file).")

    if args.local:
        from engine.audio.watermark import detect_watermark

        res = detect_watermark(Path(target).read_bytes())
    else:
        with _make_client(args) as client:
            res = client.verify_watermark(target)

    detected = bool(res.get("detected"))
    verified = bool(res.get("verified"))
    lines = [
        f"Watermark detected={detected}, verified={verified}",
    ]
    if res.get("payload"):
        p = res["payload"]
        lines.append(
            f"  profile={p.get('pid')} model={p.get('mod')} ts={p.get('ts')} sig={p.get('sig')}"
        )
    elif res.get("reason"):
        lines.append(f"  reason={res.get('reason')}")
    _emit(args, res, lines)
    return 0 if (detected and verified) else 1


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--url",
        default=argparse.SUPPRESS,
        help=f"VOXORA API base URL (default: VOXORA_URL or {DEFAULT_BASE_URL})",
    )
    common.add_argument(
        "--api-key",
        default=argparse.SUPPRESS,
        help="API key for X-API-Key auth (default: VOXORA_API_KEY)",
    )
    common.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit machine-readable JSON output",
    )

    parser = argparse.ArgumentParser(
        prog="voxora",
        description="VOXORA Voice Cloning Engine CLI",
        parents=[common],
    )
    parser.set_defaults(url=None, api_key=None, json=False)
    sub = parser.add_subparsers(dest="command", required=True)

    # serve
    p_serve = sub.add_parser("serve", parents=[common], help="Start the VOXORA FastAPI server")
    p_serve.add_argument("--host", default=os.getenv("VOXORA_HOST", "127.0.0.1"))
    p_serve.add_argument("--port", type=int, default=int(os.getenv("VOXORA_PORT", "8000")))
    p_serve.add_argument("--reload", action="store_true")
    p_serve.add_argument("--preload", action="store_true", help="Preload OmniVoice model on startup")
    p_serve.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Worker process count (must remain 1 in VOXORA_ENV=production due to process-local security/GPU state)",
    )
    p_serve.set_defaults(func=_cmd_serve)

    # keygen
    p_keygen = sub.add_parser("keygen", parents=[common], help="Generate a 32-byte AES-256 VOXORA_MASTER_KEY")
    p_keygen.add_argument("--raw", action="store_true", help="Print only the base64 key without VOXORA_MASTER_KEY=")
    p_keygen.add_argument("--count", type=int, default=1, help="Number of keys to generate")
    p_keygen.set_defaults(func=_cmd_keygen)

    # doctor
    p_doctor = sub.add_parser("doctor", parents=[common], help="Inspect Python, GPU, ffmpeg, and env readiness")
    p_doctor.add_argument("--strict", action="store_true", help="Fail unless key, ffmpeg, and model directory are present")
    p_doctor.set_defaults(func=_cmd_doctor)

    # health
    p_health = sub.add_parser("health", parents=[common], help="Check /health (and optionally /ready) on a running server")
    p_health.add_argument("--ready", action="store_true", help="Also probe GET /ready")
    p_health.set_defaults(func=_cmd_health)

    # profile CRUD + consent
    p_prof = sub.add_parser("profile", parents=[common], help="Manage encrypted voice profiles and consent")
    prof_sub = p_prof.add_subparsers(dest="profile_command", required=True)

    p_plist = prof_sub.add_parser("list", parents=[common], help="List or search profiles")
    p_plist.add_argument("-q", "--query", default=None, help="Filter by profile name or ID")
    p_plist.set_defaults(func=_cmd_profile_list)

    p_pcreate = prof_sub.add_parser("create", parents=[common], help="Register a new encrypted voice profile")
    p_pcreate.add_argument("--file", required=True, help="Path to reference WAV audio (5-60s, >=16kHz)")
    p_pcreate.add_argument("--name", required=True, help="Human-readable speaker profile name")
    p_pcreate.add_argument("--subject-type", default="self", choices=["self", "third_party"])
    p_pcreate.add_argument("--statement-version", default="v1")
    p_pcreate.add_argument("--scope", default="tts_synthesis", help="Comma-separated or JSON consent scopes")
    p_pcreate.add_argument("--notes", default="")
    p_pcreate.add_argument("--profile-id", default=None)
    p_pcreate.add_argument("--reference-text", default=None, help="Exact transcript of the reference audio")
    p_pcreate.set_defaults(func=_cmd_profile_create)

    p_pget = prof_sub.add_parser("get", parents=[common], help="Fetch profile metadata")
    p_pget.add_argument("profile_id")
    p_pget.set_defaults(func=_cmd_profile_get)

    p_pupdate = prof_sub.add_parser("update", parents=[common], help="Rename or activate/deactivate a profile")
    p_pupdate.add_argument("profile_id")
    p_pupdate.add_argument("--name", default=None)
    act_group = p_pupdate.add_mutually_exclusive_group()
    act_group.add_argument("--active", dest="active", action="store_true", default=None)
    act_group.add_argument("--inactive", dest="active", action="store_false")
    p_pupdate.set_defaults(func=_cmd_profile_update)

    p_pexport = prof_sub.add_parser("export", parents=[common], help="Export profile metadata, consent, and audit JSON")
    p_pexport.add_argument("profile_id")
    p_pexport.add_argument("--out", default=None, help="Optional file path to save the export JSON")
    p_pexport.set_defaults(func=_cmd_profile_export)

    p_prevoke = prof_sub.add_parser("revoke", parents=[common], help="Revoke consent and purge profile audio/embeddings")
    p_prevoke.add_argument("profile_id")
    p_prevoke.set_defaults(func=_cmd_profile_revoke)

    p_pdel = prof_sub.add_parser("delete", parents=[common], help="Delete profile and emit SHA-256 deletion receipt")
    p_pdel.add_argument("profile_id")
    p_pdel.set_defaults(func=_cmd_profile_delete)

    p_pch = prof_sub.add_parser("consent-challenge", parents=[common], help="Generate a spoken consent anti-replay phrase")
    p_pch.add_argument("--name", default="speaker")
    p_pch.add_argument("--profile-id", default=None, help="Bind challenge to a specific voice profile ID")
    p_pch.set_defaults(func=_cmd_profile_consent_challenge)

    p_pver = prof_sub.add_parser("verify-consent", parents=[common], help="Verify spoken consent audio against a profile")
    p_pver.add_argument("profile_id")
    p_pver.add_argument("--file", required=True, help="Spoken challenge WAV path")
    p_pver.add_argument("--phrase", required=True, help="Expected challenge phrase")
    p_pver.add_argument("--challenge-id", default=None)
    p_pver.add_argument("--language", default="english")
    p_pver.set_defaults(func=_cmd_profile_verify_consent)

    # clone
    p_clone = sub.add_parser("clone", parents=[common], help="Synthesize speech using a registered voice profile")
    p_clone.add_argument("--profile", required=True, help="Voice profile ID")
    p_clone.add_argument("--text", required=True, help="Text to synthesize")
    p_clone.add_argument("--out", required=True, help="Output audio file path")
    p_clone.add_argument("--long", action="store_true", help="Use /synthesize/long endpoint (up to 2000 chars)")
    p_clone.add_argument("--stream", action="store_true", help="Use /synthesize/stream NDJSON chunked streaming")
    p_clone.add_argument("--language", default=None, help="Language code (en, ta, ta-en, etc.)")
    p_clone.add_argument("--speed", type=float, default=None, help="Speed ratio (0.5 - 2.0)")
    p_clone.add_argument("--emotion", default=None, help="Expressive emotion instruction")
    p_clone.add_argument("--auto-sentiment", action="store_true", help="Infer emotion from text sentiment")
    p_clone.add_argument("--normalize-text", action="store_true", help="Apply EN/TA/Tanglish text normalization")
    p_clone.add_argument("--normalize-loudness", action="store_true", help="Normalize output loudness to -18 dBFS")
    p_clone.add_argument("--format", default="wav", choices=["wav", "ulaw_8k", "mp3", "opus"])
    p_clone.add_argument("--no-watermark", action="store_true", help="Disable PCM-16 provenance watermark")
    p_clone.set_defaults(func=_cmd_clone)

    # batch
    p_batch = sub.add_parser("batch", parents=[common], help="Synthesize multiple lines via POST /synthesize/batch")
    p_batch.add_argument("--profile", required=True)
    p_batch.add_argument("--lines", nargs="*", default=None)
    p_batch.add_argument("--input-file", default=None, help="UTF-8 text file with one utterance per line")
    p_batch.add_argument("--out-dir", required=True, help="Directory to write generated audio files")
    p_batch.add_argument("--language", default=None)
    p_batch.add_argument("--speed", type=float, default=None)
    p_batch.add_argument("--normalize-loudness", action="store_true")
    p_batch.add_argument("--format", default="wav", choices=["wav", "ulaw_8k", "mp3", "opus"])
    p_batch.set_defaults(func=_cmd_batch)

    # rewrite
    p_rw = sub.add_parser("rewrite", parents=[common], help="Rewrite or adapt text register via POST /text/rewrite")
    p_rw.add_argument("--text", required=True)
    p_rw.add_argument("--language", default="ta")
    p_rw.add_argument("--register", default="neutral", choices=["formal", "neutral", "casual", "slang"])
    p_rw.set_defaults(func=_cmd_rewrite)

    # watermark-check
    p_wm = sub.add_parser("watermark-check", parents=[common], help="Verify VOXORA PCM-16 provenance watermark")
    p_wm.add_argument("file", nargs="?", default=None, help="WAV file to verify")
    p_wm.add_argument("--file", dest="file_flag", default=None, help="WAV file to verify")
    p_wm.add_argument("--local", action="store_true", help="Verify locally offline without calling the API server")
    p_wm.set_defaults(func=_cmd_watermark_check)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    handler: Callable[[argparse.Namespace], int] = args.func
    try:
        return int(handler(args))
    except (VoxoraClientError, ValueError, FileNotFoundError, RuntimeError) as exc:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(exc)}), file=sys.stderr)
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
