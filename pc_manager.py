# -*- coding: utf-8 -*-
# PyQt6 기반 PC 관리 위젯 (Windows)
# 기능: 로그인(전체화면 모니터 한 장), 메인(우상단 스폰), '부원 작업물/다운로드' 버튼,
#       Admin(admin/admin) 시 시작프로그램(Startup) 관리(바로가기 생성/삭제) + 로그/CSV 폴더 열기 + 하단 버전 라벨
#       + 관리자 비밀번호 변경(평문 입력)
import os, sys, csv, json, logging, subprocess, platform, shlex
from pathlib import Path
from datetime import datetime
from logging.handlers import TimedRotatingFileHandler
from contextlib import suppress

from PyQt6.QtCore import Qt, QRect
from PyQt6.QtGui import QGuiApplication, QCursor, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QWidget, QDialog, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QHBoxLayout, QFrame, QMessageBox
)

APP_NAME = "PCManager"
TOP_RIGHT_MARGIN = 4  # 메인 창 우상단 여백(px)

# ─────────────────────────────────────────────────────────────────────────────
# 실행/리소스 경로 헬퍼 (번들 포함 + dist 폴더 폴백 모두 지원)
def get_app_dir() -> Path:
    """사용자가 실행한 exe(또는 소스)의 위치 폴더를 반환."""
    if getattr(sys, "frozen", False):
        p = Path(sys.argv[0]).resolve()
        return p.parent if p.exists() else Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent

def resource_path(rel_path: str) -> str:
    """리소스 탐색 우선순위: 1) _MEIPASS → 2) exe 폴더(dist) → 3) 소스 폴더."""
    rel = Path(rel_path)
    # 1) PyInstaller 번들 내부
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", ""))
        p1 = (meipass / rel)
        if p1.exists():
            return str(p1.resolve())
        # 2) 원 exe 폴더(dist)
        p2 = (get_app_dir() / rel)
        if p2.exists():
            return str(p2.resolve())
    # 3) 소스 폴더
    p3 = (Path(__file__).resolve().parent / rel)
    return str(p3.resolve())

# ─────────────────────────────────────────────────────────────────────────────
def try_run_updater_and_exit():
    # ★ 무한 루프 방지: 업데이터가 재실행한 1회는 스킵
    if os.environ.get("SKIP_UPDATER_ONCE") == "1" or "--no-updater" in sys.argv:
        logging.info("Updater skip(once) → continue app startup")
        return

    logging.info("Updater Launch")
    exe_dir = get_app_dir()
    updater = exe_dir / "updater.exe"
    target = Path(sys.argv[0]).resolve()
    logging.info(f"Updater path: {updater} / exists={updater.exists()}")
    logging.info(f"App target: {target}")

    if not updater.exists():
        logging.warning("Updater not found in exe dir → skip updater flow")
        return

    try:
        logging.info("Updater Run")
        # Spyder/IDE에서도 부모 콘솔과 분리
        creationflags = 0
        with suppress(Exception):
            creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        subprocess.Popen(
            [str(updater), "--app", str(target), "--silent"],
            close_fds=True,
            creationflags=creationflags
        )
        logging.info("Updater spawned, exiting self")

        logging.shutdown()
        # IDE가 SystemExit를 잡는 문제 회피
        if os.environ.get("SPYDER_KERNEL") or 'IPython' in sys.modules:
            os._exit(0)
        else:
            sys.exit(0)
    except Exception as e:
        logging.error(f"업데이터 실행 실패: {e}")  # 실패 시 계속 앱 실행

# ─────────────────────────────────────────────────────────────────────────────
# ★ 버전 문자열: version.json 단일 소스
def _resolve_version() -> str:
    try:
        vfile = get_app_dir() / "version.json"
        if vfile.exists():
            data = json.loads(vfile.read_text(encoding="utf-8"))
            v = data.get("version")
            if v:
                return str(v)
    except Exception:
        pass
    return "v1.0"
APP_VERSION = _resolve_version()

# ─────────────────────────────────────────────────────────────────────────────
# 유틸
def open_folder(path: str, parent: QWidget | None = None):
    p = os.path.normpath(path)
    try:
        os.startfile(p)  # Windows
        logging.info(f"폴더 열기: {p}")
    except Exception as e:
        logging.error(f"폴더 열기 실패: {p} / {e}")
        if parent:
            QMessageBox.critical(parent, "오류", f"폴더를 열 수 없습니다:\n{p}\n\n{e}")

# ─────────────────────────────────────────────────────────────────────────────
# Startup 폴더(.lnk) 기반 자동시작 관리
def get_startup_dir() -> Path:
    """사용자 Startup 폴더 경로"""
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / r"Microsoft\Windows\Start Menu\Programs\Startup"

def startup_shortcut_path() -> Path:
    """생성/삭제할 바로가기(.lnk) 경로"""
    return get_startup_dir() / f"{APP_NAME}.lnk"

def open_startup_folder(parent: QWidget | None = None):
    try:
        os.startfile(str(get_startup_dir()))
    except Exception as e:
        logging.error(f"Startup 폴더 열기 실패: {e}")
        if parent:
            QMessageBox.critical(parent, "오류", f"Startup 폴더를 열 수 없습니다.\n{e}")

def _find_main_exe() -> Path | None:
    """바로가기 대상이 될 exe 후보 탐색(우선순위: PCManager → pc_manager → pcmanager → updater)"""
    base = get_app_dir()
    cand = [
        base / "PCManager.exe",
        base / "pc_manager.exe",
        base / "pcmanager.exe",
        base / "updater.exe",
    ]
    for c in cand:
        if c.exists():
            return c
    return None

def create_startup_shortcut(parent: QWidget | None = None) -> bool:
    """PowerShell을 사용해 WScript.Shell로 .lnk 생성"""
    target = _find_main_exe()
    if not target:
        QMessageBox.warning(parent, "시작프로그램",
                            "대상 실행 파일을 찾지 못했습니다.\n(PCManager.exe / pc_manager.exe / pcmanager.exe / updater.exe)")
        return False

    lnk = startup_shortcut_path()
    startup = get_startup_dir()
    try:
        startup.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        QMessageBox.critical(parent, "오류", f"Startup 폴더 생성 실패: {e}")
        return False

    # PowerShell 스크립트(한 줄): 바로가기 생성
    # - TargetPath: 대상 exe
    # - WorkingDirectory: exe 폴더
    # - IconLocation: 대상 exe 아이콘
    ps = f"""
$Wsh = New-Object -ComObject WScript.Shell;
$S = $Wsh.CreateShortcut('{str(lnk).replace("'", "''")}');
$S.TargetPath = '{str(target).replace("'", "''")}';
$S.WorkingDirectory = '{str(target.parent).replace("'", "''")}';
$S.IconLocation = '{str(target).replace("'", "''")},0';
$S.Save();
"""
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            check=True, capture_output=True, text=True
        )
        logging.info(f"Startup 바로가기 생성: {lnk}")
        return True
    except subprocess.CalledProcessError as e:
        logging.error(f"바로가기 생성 실패: {e.stderr or e}")
        QMessageBox.critical(parent, "오류", f"바로가기 생성 실패:\n{e.stderr or e}")
        return False

def delete_startup_shortcut() -> bool:
    lnk = startup_shortcut_path()
    try:
        if lnk.exists():
            lnk.unlink()
            logging.info(f"Startup 바로가기 삭제: {lnk}")
        return True
    except Exception as e:
        logging.error(f"바로가기 삭제 실패: {e}")
        return False

def startup_shortcut_exists() -> bool:
    return startup_shortcut_path().exists()

# ─────────────────────────────────────────────────────────────────────────────
# 설정/로깅/CSV
class ConfigManager:
    def __init__(self, path='config.json'):
        self.path = Path(path)
        self.config: dict = {}
        self._load_or_create()

    @staticmethod
    def _desktop_dir() -> Path:
        return Path.home() / "Desktop"

    @classmethod
    def _default_paths(cls) -> dict[str, str]:
        desktop = cls._desktop_dir()
        members = desktop / "부원 작업물"
        downloads = Path.home() / "Downloads"
        try:
            members.mkdir(parents=True, exist_ok=True)  # 시작 시 보장
        except Exception as e:
            logging.warning(f"'부원 작업물' 폴더 생성 실패: {e}")
        return {"부원 작업물": str(members), "다운로드": str(downloads)}

    def _load_or_create(self):
        # ★ 로그/CSV는 exe 폴더 하위 logs/에 절대경로로 기록
        logs_dir = get_app_dir() / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)

        default_cfg = {
            "log_file": str(logs_dir / "pc_log.csv"),
            "app_log_file": str(logs_dir / "app.log"),
            "folder_paths": self._default_paths(),
            "ui": {"theme": "dark"},
            "admin": {"user": "admin", "password": "admin"}
        }
        if self.path.exists():
            try:
                self.config = json.loads(self.path.read_text(encoding="utf-8"))
                # 경로 보정: 상대경로가 들어있다면 절대경로로 수정
                for k in ("log_file", "app_log_file"):
                    p = Path(self.config.get(k, default_cfg[k]))
                    if not p.is_absolute():
                        p = logs_dir / p.name
                    p.parent.mkdir(parents=True, exist_ok=True)
                    self.config[k] = str(p)
                self.config["folder_paths"] = self._default_paths()  # 버튼 경로 동기화
                logging.info(f"'{self.path.name}'에서 설정을 불러왔습니다.")
            except Exception:
                with suppress(Exception):
                    self.path.replace(self.path.with_suffix(".bak"))
                self.config = default_cfg
                self._save()
                logging.info("설정 손상 → 기본 설정으로 복구했습니다.")
        else:
            self.config = default_cfg
            self._save()
            logging.info(f"'{self.path.name}'가 없어 기본 설정 파일을 생성했습니다.")

    def _save(self):
        try:
            self.path.write_text(json.dumps(self.config, ensure_ascii=False, indent=4), encoding="utf-8")
        except Exception as e:
            logging.error(f"설정 저장 실패: {e}")

    def get(self, key, default=None):
        return self.config.get(key, default)

class AppLogger:
    def __init__(self, file_path: str):
        self.path = Path(file_path)
        # 부모 폴더 보장
        with suppress(Exception):
            self.path.parent.mkdir(parents=True, exist_ok=True)

        if not self.path.exists():
            try:
                with self.path.open('w', newline='', encoding='utf-8-sig') as f:
                    csv.writer(f).writerow(['Timestamp', 'Name', 'StudentID', 'Event'])
            except Exception as e:
                logging.error(f"로그 파일 초기화 실패: {e}")

    def log_event(self, user: dict, event: str):
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        try:
            with self.path.open('a', newline='', encoding='utf-8-sig') as f:
                csv.writer(f).writerow([ts, user.get('name'), user.get('student_id'), event])
            logging.info(f"'{event}' 이벤트가 기록되었습니다.")
        except Exception as e:
            logging.error(f"로그 기록 실패: {e}")

def setup_root_logger(log_file: str):
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    root.setLevel(logging.INFO)
    fmt = logging.Formatter('%(asctime)s [%(levelname)s] - %(message)s')
    # 부모 폴더 생성 보장
    try:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    fh = TimedRotatingFileHandler(log_file, when="midnight", backupCount=7, encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(); sh.setFormatter(fmt)
    root.addHandler(fh); root.addHandler(sh)

# ─────────────────────────────────────────────────────────────────────────────
# 로그인(현재 모니터 전체화면, 카드 중앙)
class LoginDialog(QDialog):
    def __init__(self, config: ConfigManager, parent=None):
        super().__init__(parent)
        self.cfg = config
        self.name: str | None = None
        self.student_id: str | None = None
        self.is_admin: bool = False

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowModality(Qt.WindowModality.ApplicationModal)

        # 레이아웃(중앙 카드)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame(self)
        card.setFrameShape(QFrame.Shape.NoFrame)
        card.setStyleSheet("QFrame{background:rgba(30,30,30,0.9);border-radius:12px;}"
                           "QLabel{color:white;} QLineEdit{height:36px;} QPushButton{height:40px;}")
        card.setFixedWidth(520)
        v = QVBoxLayout(card); v.setContentsMargins(24,28,24,24); v.setSpacing(12)

        # 로고 이미지 (제목 위)
        logo_lbl = QLabel(card)
        logo_path = resource_path("asset/logo.png")
        pm = QPixmap(logo_path)
        if pm.isNull():
            logging.warning(f"로그인 로고 이미지를 불러올 수 없습니다: {logo_path}")
        else:
            pm = pm.scaledToWidth(180, Qt.TransformationMode.SmoothTransformation)
            logo_lbl.setPixmap(pm)
            logo_lbl.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        v.addWidget(logo_lbl)

        title = QLabel("로그인", card); title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        title.setStyleSheet("font-size:22px; font-weight:700;")
        v.addWidget(title)

        lbl1 = QLabel("이름", card)
        self.e_name = QLineEdit(card); self.e_name.setPlaceholderText("이름을 입력하세요")
        v.addWidget(lbl1); v.addWidget(self.e_name)

        lbl2 = QLabel("학번/비밀번호", card)
        self.e_sid = QLineEdit(card); self.e_sid.setPlaceholderText("학번(일반) 또는 비밀번호(Admin)")
        v.addWidget(lbl2); v.addWidget(self.e_sid)

        btn = QPushButton("확인(Enter)", card); btn.clicked.connect(self.try_login)
        v.addWidget(btn)

        root.addWidget(card)

        # 현재 커서가 있는 모니터(없으면 주 모니터)에 풀스크린로 표시
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        geo: QRect = scr.geometry()
        self.setGeometry(geo)
        self.showFullScreen()
        self.activateWindow(); self.raise_(); self.e_name.setFocus()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.try_login()
        elif e.key() == Qt.Key.Key_Escape:
            self.reject()
        else:
            super().keyPressEvent(e)

    def try_login(self):
        name = self.e_name.text().strip()
        sid  = self.e_sid.text().strip()
        if not (name and sid):
            QMessageBox.warning(self, "입력 필요", "이름과 학번/비밀번호를 모두 입력하세요.")
            return
        adm = self.cfg.get("admin", {})
        if name == adm.get("user") and sid == adm.get("password"):
            self.is_admin = True
        self.name, self.student_id = name, sid
        self.accept()

# ─────────────────────────────────────────────────────────────────────────────
# 비밀번호 변경 다이얼로그(평문 입력)
class ChangePasswordDialog(QDialog):
    def __init__(self, cfgmgr: ConfigManager, parent=None):
        super().__init__(parent)
        self.cfgmgr = cfgmgr
        self.setWindowTitle("관리자 비밀번호 변경")
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        self.cur = QLineEdit(self); self.cur.setPlaceholderText("현재 비밀번호 (평문)")
        self.new1 = QLineEdit(self); self.new1.setPlaceholderText("새 비밀번호 (평문)")
        self.new2 = QLineEdit(self); self.new2.setPlaceholderText("새 비밀번호 확인 (평문)")

        layout.addWidget(self.cur); layout.addWidget(self.new1); layout.addWidget(self.new2)

        btn = QPushButton("변경", self); btn.clicked.connect(self.try_change)
        layout.addWidget(btn)

    def try_change(self):
        cur_pw = (self.cur.text() or "").strip()
        new1   = (self.new1.text() or "").strip()
        new2   = (self.new2.text() or "").strip()

        admin_cfg = self.cfgmgr.get("admin", {}) or {}
        if cur_pw != admin_cfg.get("password", ""):
            QMessageBox.warning(self, "실패", "현재 비밀번호가 올바르지 않습니다.")
            return
        if not new1:
            QMessageBox.warning(self, "실패", "새 비밀번호를 입력하세요.")
            return
        if new1 != new2:
            QMessageBox.warning(self, "실패", "새 비밀번호 확인이 일치하지 않습니다.")
            return

        admin_cfg["password"] = new1
        self.cfgmgr.config["admin"] = admin_cfg
        self.cfgmgr._save()
        QMessageBox.information(self, "성공", "비밀번호가 변경되었습니다.")
        self.accept()

# ─────────────────────────────────────────────────────────────────────────────
# 메인 창(작업영역 우상단, 세로 가변)
class MainWindow(QWidget):
    def __init__(self, cfgmgr: ConfigManager, user_info: dict, is_admin: bool):
        super().__init__()
        self.cfgmgr = cfgmgr
        self.cfg = cfgmgr.config
        self.user_info = user_info
        self.is_admin = is_admin
        self.logger = AppLogger(self.cfg.get("log_file"))

        self.setWindowTitle("PC 관리")
        self.setFixedWidth(340)
        self.setMinimumHeight(220)

        # 종료 로깅 제어 플래그
        self._exit_logged = False
        self._shutdown_requested = False

        # 레이아웃
        root = QVBoxLayout(self); root.setContentsMargins(10,10,10,10); root.setSpacing(8)

        title = QLabel(f"{user_info['name']}님" + (" (관리자)" if is_admin else ""))
        title.setStyleSheet("font-weight:700; font-size:16px;")
        root.addWidget(title)

        # 버튼: '부원 작업물', '다운로드'
        for name, path in self.cfg.get("folder_paths", {}).items():
            b = QPushButton(name); b.setMinimumHeight(40)
            b.clicked.connect(lambda _, p=path: open_folder(p, self))
            root.addWidget(b)

        if is_admin:
            sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
            root.addWidget(sep)

            admin_lbl = QLabel("관리자 도구"); admin_lbl.setStyleSheet("font-weight:700;")
            root.addWidget(admin_lbl)

            # ★ Startup(바로가기) 기반 자동시작 관리
            self.startup_btn = QPushButton(""); self.startup_btn.setMinimumHeight(36)
            self.startup_btn.clicked.connect(self.manage_startup_shortcut)
            root.addWidget(self.startup_btn); self.refresh_startup_btn()

            open_log = QPushButton("앱 로그 폴더 열기"); open_log.setMinimumHeight(36)
            open_log.clicked.connect(lambda: open_folder(str(Path(self.cfg.get("app_log_file")).resolve().parent), self))
            root.addWidget(open_log)

            open_csv = QPushButton("로그인 기록(CSV) 폴더 열기"); open_csv.setMinimumHeight(36)
            open_csv.clicked.connect(lambda: open_folder(str(Path(self.cfg.get("log_file")).resolve().parent), self))
            root.addWidget(open_csv)

            change_pw = QPushButton("관리자 비밀번호 변경"); change_pw.setMinimumHeight(36)
            change_pw.clicked.connect(self.change_password)
            root.addWidget(change_pw)

        # 하단: 종료 버튼 + 버전 라벨
        bottom = QHBoxLayout()
        quit_btn = QPushButton("PC 종료"); quit_btn.setStyleSheet("background:#d32f2f; color:white;")
        quit_btn.clicked.connect(self.do_shutdown)
        bottom.addWidget(quit_btn); bottom.addStretch(1)
        ver_lbl = QLabel(f"버전 {APP_VERSION} dev by. binn")
        ver_lbl.setStyleSheet("font-size:10px; color:gray;")
        bottom.addWidget(ver_lbl)
        root.addLayout(bottom)

        # 세로 자동 맞춤 후 우상단 이동
        self.adjustSize()
        self.move_to_top_right()

        # aboutToQuit 훅(백업용)
        app = QApplication.instance()
        if app:
            app.aboutToQuit.connect(self._on_about_to_quit)

        # 로그인 이벤트 기록
        self.logger.log_event(self.user_info, 'LOGIN')

    # ========= 종료 로깅 관련 추가 =========
    def _log_exit_once(self, event_name: str = 'EXIT'):
        if not self._exit_logged:
            self.logger.log_event(self.user_info, event_name)
            self._exit_logged = True

    def _on_about_to_quit(self):
        if not self._exit_logged:
            self._log_exit_once('EXIT')

    def closeEvent(self, e):
        if not self._shutdown_requested:
            self._log_exit_once('EXIT')
        e.accept()
    # ====================================

    def move_to_top_right(self):
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        work: QRect = scr.availableGeometry()
        x = work.right() - self.width() - TOP_RIGHT_MARGIN
        y = work.top() + TOP_RIGHT_MARGIN
        self.move(x, y)

    # Startup(.lnk) 관리
    def refresh_startup_btn(self):
        state = "켜짐" if startup_shortcut_exists() else "꺼짐"
        self.startup_btn.setText(f"Windows 시작프로그램(바로가기): {state}")

    def manage_startup_shortcut(self):
        # 폴더 먼저 열어줌(시각적 피드백)
        open_startup_folder(self)

        if startup_shortcut_exists():
            # 삭제 여부 확인
            r = QMessageBox.question(
                self, "시작프로그램",
                "현재 시작프로그램에 등록되어 있습니다.\n바로가기를 삭제하여 자동시작을 해제할까요?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if r == QMessageBox.StandardButton.Yes:
                if not delete_startup_shortcut():
                    QMessageBox.critical(self, "오류", "바로가기 삭제에 실패했습니다.")
        else:
            # 생성 여부 확인
            r = QMessageBox.question(
                self, "시작프로그램",
                "현재 시작프로그램에 등록되어 있지 않습니다.\n바로가기를 생성하여 자동시작을 켤까요?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if r == QMessageBox.StandardButton.Yes:
                if not create_startup_shortcut(self):
                    QMessageBox.critical(self, "오류", "바로가기 생성에 실패했습니다.")

        # 사용자가 직접 폴더에서 조작했을 수도 있으니, 버튼 상태 갱신
        self.refresh_startup_btn()

    def change_password(self):
        dlg = ChangePasswordDialog(self.cfgmgr, self)
        dlg.exec()

    # 종료
    def do_shutdown(self):
        if QMessageBox.question(self, "PC 종료",
                                "정말 종료하시겠습니까?\n진행 중인 작업이 있을 수 있습니다.",
                                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                                QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Ok:
            self._shutdown_requested = True
            self._log_exit_once('SHUTDOWN')
            try:
                subprocess.run(["shutdown", "/s", "/t", "0"], shell=True)
            except Exception as e:
                QMessageBox.critical(self, "오류", f"종료 명령 실패: {e}")

# ─────────────────────────────────────────────────────────────────────────────
def main():
    # 로거
    cfgmgr = ConfigManager()
    setup_root_logger(cfgmgr.get("app_log_file"))

    # (선택) 부팅 자동시작 진입 여부 확인용 probe 로그
    try:
        probe = get_app_dir() / "autostart_probe.log"
        with probe.open("a", encoding="utf-8") as f:
            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] pc_manager started (APP_VERSION={APP_VERSION})\n")
    except Exception:
        pass

    # 여기서 업데이터 시도 → 로깅이 파일에 남음
    try_run_updater_and_exit()

    # Qt 앱
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(resource_path("asset/mirus.ico")))

    # 로그인
    login = LoginDialog(cfgmgr)
    if login.exec() == QDialog.DialogCode.Accepted and login.name:
        user = {'name': login.name, 'student_id': login.student_id}
        logging.info(f"로그인 성공: {user['name']}")

        w = MainWindow(cfgmgr=cfgmgr, user_info=user, is_admin=login.is_admin)
        w.show()
        sys.exit(app.exec())
    else:
        logging.warning("로그인이 취소되어 프로그램을 종료합니다.")

if __name__ == "__main__":
    if platform.system() != "Windows":
        print("이 프로그램은 Windows용으로 작성되었습니다.")
    main()
