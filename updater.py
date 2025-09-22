# -*- coding: utf-8 -*-
"""
PC 관리 위젯 자동 업데이터 (개선판, exe/zip 자산 모두 지원)
- 의미적 버전 비교
- 재시도 / 타임아웃 / User-Agent
- 안전한 ZIP 해제(Zip Slip 방지)
- 임시 폴더 전개 후 원자적 교체
- ZIP 자산 없으면 EXE 자산 다운받아 교체
- 간단한 싱글 인스턴스 보호(락파일)
- CLI 인자 지원: --app, --repo, --current, --asset, --silent
※ 무결성(해시/서명) 검증은 의도적으로 제외

[포함된 패치]
1) 실행 중 업데이터 자기보호 + 불필요 파일 스킵 (atomic_deploy에서 보호 목록 제외)
2) 자산 선택 규칙 강화 (ZIP/EXE 중 프로젝트 키워드 우선 선택)
3) 앱 재실행 시 환경변수 SKIP_UPDATER_ONCE=1 주입 → 무한 루프 방지
4) ★ 업데이트 성공 시 version.json 기록(미포함 자산 대비), 업데이트 없을 때도 현재 버전 기록 동기화
"""
import argparse
import logging
import os
import shutil
import subprocess
import zipfile
from contextlib import suppress
from pathlib import Path
from logging.handlers import TimedRotatingFileHandler
import sys
import json
import requests
from packaging.version import Version, InvalidVersion
from requests.adapters import HTTPAdapter, Retry

# ─────────────────────────────────────────────────────────────────────────────
class Config:
    GITHUB_REPO = "BinnHong/pc-manager-widget"
    CURRENT_VERSION = "v1.0.2"
    MAIN_APP_EXE = "PCManager.exe"
    ASSET_NAME = None

    @staticmethod
    def base_dir() -> Path:
        if getattr(sys, "frozen", False):
            return Path(sys.executable).resolve().parent
        return Path(__file__).resolve().parent

    APP_DIR = base_dir()
    LOG_FILE = str(APP_DIR / "updater.log")
    LOCK_FILE = APP_DIR / ".updater.lock"
    VERSION_FILE = APP_DIR / "version.json"

# 보호/스킵 파일
SKIP_NAMES = {
    Path(Config.LOCK_FILE).name,
    "updater.exe",
    "updater.log",
}

ASSET_KEYWORDS = ["pcmanager", "pc-manager", "manager"]

# ─────────────────────────────────────────────────────────────────────────────
def setup_logger():
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    root.setLevel(logging.INFO)
    fmt = logging.Formatter('%(asctime)s [%(levelname)s] - %(message)s')

    fhandler = TimedRotatingFileHandler(Config.LOG_FILE, when="midnight", backupCount=7, encoding="utf-8")
    fhandler.setFormatter(fmt)
    shandler = logging.StreamHandler(); shandler.setFormatter(fmt)

    root.addHandler(fhandler); root.addHandler(shandler)

def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": "pc-manager-updater/1.0"})
    retries = Retry(
        total=3, connect=3, read=3, backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET"])
    )
    s.mount("https://", HTTPAdapter(max_retries=retries))
    return s

def is_newer(latest_tag: str, current_tag: str) -> bool:
    try:
        return Version(latest_tag.lstrip('v')) > Version(current_tag.lstrip('v'))
    except InvalidVersion:
        logging.warning(f"버전 파싱 실패(latest={latest_tag}, current={current_tag})")
        return False

def safe_extract_all(zip_path: Path, dest_dir: Path):
    dest_dir = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, 'r') as zf:
        for m in zf.infolist():
            target = dest_dir / m.filename
            resolved = target.resolve()
            if not str(resolved).startswith(str(dest_dir)):
                raise RuntimeError(f"Zip path traversal detected: {m.filename}")
        zf.extractall(dest_dir)

def replace_file_atomic(src: Path, dst: Path):
    with suppress(OSError):
        if dst.exists():
            dst.unlink()
    shutil.move(str(src), str(dst))

def atomic_deploy(tmp_dir: Path, app_dir: Path):
    for root, _, files in os.walk(tmp_dir):
        rel = Path(root).relative_to(tmp_dir)
        target_root = app_dir / rel
        target_root.mkdir(parents=True, exist_ok=True)
        for f in files:
            if f in SKIP_NAMES:
                logging.info(f"배포 제외(보호 파일): {f}")
                continue
            src = Path(root) / f
            dst = target_root / f
            replace_file_atomic(src, dst)

def pick_asset(assets: list[dict]) -> str | None:
    def filter_by_ext(ext: str):
        return [a for a in assets if str(a.get("name", "")).lower().endswith(ext)]
    def score(a: dict) -> int:
        n = a.get("name", "").lower()
        return 0 if any(k in n for k in ASSET_KEYWORDS) else 1

    zips = filter_by_ext(".zip")
    exes = filter_by_ext(".exe")

    if zips:
        zips.sort(key=score)
        return zips[0].get("browser_download_url")

    if exes:
        exes.sort(key=score)
        return exes[0].get("browser_download_url")

    return None

# ─────────────────────────────────────────────────────────────────────────────
def write_version_file(tag: str | None):
    """version.json에 {"version": "<tag>"} 기록. 실패는 치명적이지 않음."""
    try:
        if not tag:
            tag = Config.CURRENT_VERSION
        payload = {"version": str(tag)}
        Config.VERSION_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        logging.info(f"version.json 기록 완료: {payload}")
    except Exception as e:
        logging.error(f"version.json 기록 실패: {e}")

class Updater:
    def __init__(self, app_path: Path | None = None, silent: bool = False):
        self.session = make_session()
        self.explicit_app_path = app_path
        self.silent = silent

    @property
    def app_path(self) -> Path:
        if self.explicit_app_path:
            return self.explicit_app_path
        return Config.APP_DIR / Config.MAIN_APP_EXE

    def check_for_updates(self):
        api_url = f"https://api.github.com/repos/{Config.GITHUB_REPO}/releases/latest"
        logging.info(f"최신 릴리즈 조회: {api_url}")
        try:
            resp = self.session.get(api_url, timeout=(5, 10))
            resp.raise_for_status()
            data = resp.json()
            latest = data.get("tag_name")
            if not latest:
                logging.warning("tag_name 누락")
                return False, None, None

            logging.info(f"현재: {Config.CURRENT_VERSION}, 최신: {latest}")
            if not is_newer(latest, Config.CURRENT_VERSION):
                return False, latest, None

            assets = data.get("assets", []) or []
            if Config.ASSET_NAME:
                for a in assets:
                    if a.get("name") == Config.ASSET_NAME:
                        return True, latest, a.get("browser_download_url")

            url = pick_asset(assets)
            if url:
                return True, latest, url

            logging.warning("사용 가능한 자산(zip/exe)을 찾지 못했습니다. 자산 목록:")
            for a in assets:
                logging.warning(f" - {a.get('name')}: {a.get('browser_download_url')}")
            return False, latest, None

        except requests.RequestException as e:
            logging.error(f"릴리즈 조회 실패: {e}")
            return False, None, None

    def _download_to(self, url: str, out_path: Path):
        logging.info(f"다운로드 시작: {url}")
        with self.session.get(url, stream=True, timeout=(5, 60)) as r:
            r.raise_for_status()
            with out_path.open('wb') as f:
                for chunk in r.iter_content(chunk_size=1024 * 512):
                    if chunk:
                        f.write(chunk)
        logging.info(f"다운로드 완료: {out_path.name}")

    def perform_update(self, download_url: str) -> bool:
        update_tmp_dir = Config.APP_DIR / "_update_tmp"
        update_tmp_zip = Config.APP_DIR / "update.zip"
        update_tmp_exe = Config.APP_DIR / "update.exe"

        with suppress(Exception):
            if update_tmp_dir.exists():
                shutil.rmtree(update_tmp_dir)
        with suppress(OSError):
            if update_tmp_zip.exists():
                update_tmp_zip.unlink()
        with suppress(OSError):
            if update_tmp_exe.exists():
                update_tmp_exe.unlink()

        try:
            lower = download_url.lower()
            if lower.endswith(".zip"):
                self._download_to(download_url, update_tmp_zip)

                logging.info("압축 검사/해제 중...")
                update_tmp_dir.mkdir(parents=True, exist_ok=True)
                safe_extract_all(update_tmp_zip, update_tmp_dir)

                logging.info("배포(원자적 교체) 진행...")
                atomic_deploy(update_tmp_dir, Config.APP_DIR)

            elif lower.endswith(".exe"):
                self._download_to(download_url, update_tmp_exe)

                target_exe = self.app_path if self.app_path.exists() else (Config.APP_DIR / Config.MAIN_APP_EXE)
                logging.info(f"실행 파일 교체: {target_exe.name}")
                replace_file_atomic(update_tmp_exe, target_exe)

            else:
                logging.error("지원하지 않는 자산 유형입니다(확장자가 .zip/.exe 아님).")
                return False

            logging.info("업데이트 배포 완료")
            return True
        except (requests.RequestException, zipfile.BadZipFile, RuntimeError, OSError) as e:
            logging.error(f"업데이트 실패: {e}")
            return False
        finally:
            with suppress(OSError):
                if update_tmp_zip.exists():
                    update_tmp_zip.unlink()
            with suppress(OSError):
                if update_tmp_exe.exists():
                    update_tmp_exe.unlink()
            with suppress(Exception):
                if update_tmp_dir.exists():
                    shutil.rmtree(update_tmp_dir)

    def launch_app(self):
        app_path = self.app_path
        if app_path.exists():
            logging.info(f"실행: '{app_path}'")
            creationflags = 0x00000008 if self.silent else 0  # DETACHED_PROCESS
            # ★ 무한 반복 방지: 1회 스킵 플래그 전달
            env = os.environ.copy()
            env["SKIP_UPDATER_ONCE"] = "1"
            with suppress(Exception):
                subprocess.Popen([str(app_path)], creationflags=creationflags, env=env)
        else:
            logging.error(f"메인 프로그램 없음: '{app_path}'")

    def _acquire_lock(self) -> bool:
        try:
            if Config.LOCK_FILE.exists():
                logging.warning("다른 업데이터 인스턴스가 실행 중인 것으로 판단됩니다.")
                return False
            Config.LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
            return True
        except OSError as e:
            logging.error(f"락파일 생성 실패: {e}")
            return False

    def _release_lock(self):
        with suppress(OSError):
            if Config.LOCK_FILE.exists():
                Config.LOCK_FILE.unlink()

    def run(self):
        if not self._acquire_lock():
            return
        latest_seen = None
        try:
            needs_update, latest, url = self.check_for_updates()
            latest_seen = latest
            if needs_update and url:
                logging.info(f"업데이트 진행: {latest}")
                ok = self.perform_update(url)
                if ok:
                    logging.info("업데이트 성공")
                    # ★ 업데이트 성공 시 최신 태그로 version.json 기록
                    write_version_file(latest)
                else:
                    logging.error("업데이트 실패. 기존 버전으로 실행합니다.")
                    # 실패 시에도 현재 버전 정보 기록(동기화)
                    write_version_file(Config.CURRENT_VERSION)
            else:
                logging.info("업데이트 불필요 또는 자산 없음")
                # 최신 조회 성공 시 latest, 아니면 현재 버전으로 기록
                write_version_file(latest or Config.CURRENT_VERSION)

            self.launch_app()
        finally:
            self._release_lock()

# ─────────────────────────────────────────────────────────────────────────────
def parse_args():
    p = argparse.ArgumentParser(description="PCManager Updater")
    p.add_argument("--app", help="업데이트 후 실행할 앱 경로(기본: Config.MAIN_APP_EXE)")
    p.add_argument("--repo", help="GitHub <owner>/<repo> (기본: Config.GITHUB_REPO)")
    p.add_argument("--current", help="현재 버전 태그(예: v1.0)")
    p.add_argument("--asset", help="우선 다운로드할 자산명(정확 일치)")
    p.add_argument("--silent", action="store_true", help="앱 재실행 시 콘솔 없이 분리 실행")
    p.add_argument("--open-log", action="store_true", help="업데이트 완료 후 로그를 메모장으로 엽니다")
    return p.parse_args()

def open_log_in_notepad():
    try:
        subprocess.Popen(["notepad", Config.LOG_FILE])
    except Exception as e:
        logging.error(f"로그 열기 실패: {e}")

def main():
    setup_logger()
    args = parse_args()

    if args.repo:
        Config.GITHUB_REPO = args.repo
    if args.current:
        Config.CURRENT_VERSION = args.current
    if args.asset:
        Config.ASSET_NAME = args.asset

    app_path = Path(args.app).resolve() if args.app else None
    Updater(app_path=app_path, silent=args.silent).run()

    if args.open_log:
        open_log_in_notepad()

if __name__ == "__main__":
    main()
