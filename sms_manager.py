# sms_manager.py
import os
import sys
import re
import requests
import json
import csv
from datetime import datetime
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QPushButton, QTableWidget,
    QTableWidgetItem, QMessageBox, QLineEdit, QLabel, QHBoxLayout,
    QHeaderView, QProgressBar, QComboBox, QFileDialog, QTabWidget,
    QTextEdit, QSplitter, QSplashScreen
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QCoreApplication
from PyQt6.QtGui import QColor, QBrush, QIcon, QPixmap

class SMSWorker(QThread):
    """Поток для выполнения длительных операций"""
    progress = pyqtSignal(int)
    message = pyqtSignal(str)
    finished = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(self, operation_type, modem_ip, messages=None, ids=None):
        super().__init__()
        self.operation_type = operation_type  # 'fetch' или 'delete'
        self.modem_ip = modem_ip
        self.messages = messages or []
        self.ids = ids or []

    def run(self):
        try:
            if self.operation_type == 'fetch':
                self.fetch_messages()
            elif self.operation_type == 'delete':
                self.delete_messages()
        except Exception as e:
            self.error.emit(str(e))

    def fetch_messages(self):
        """Загрузка сообщений из всех хранилищ"""
        self.message.emit("Начинаем загрузку сообщений...")
        all_msgs = []

        for i, mem in enumerate([0, 1, 2]):
            self.message.emit(f"Загружаем из {MEM_STORE_NAMES.get(mem, 'Unknown')}...")
            msgs = fetch_messages(mem, self.modem_ip)
            all_msgs.extend(msgs)
            self.progress.emit((i + 1) * 33)

        # Убираем дубликаты по ID
        unique_msgs = {}
        for m in all_msgs:
            if m["id"] not in unique_msgs:
                unique_msgs[m["id"]] = m

        self.message.emit(f"Загружено {len(unique_msgs)} уникальных сообщений")
        self.finished.emit(list(unique_msgs.values()))

    def delete_messages(self):
        """Удаление сообщений"""
        total = len(self.ids)
        for i, msg_id in enumerate(self.ids):
            self.message.emit(f"Удаляем сообщение {msg_id}...")
            delete_sms(msg_id, self.modem_ip)
            self.progress.emit(int((i + 1) / total * 100))

        self.message.emit(f"Удалено {total} сообщений")
        self.finished.emit([])

def decode_ucs2(hexstr):
    """Декодирование UCS2 с улучшенной обработкой ошибок"""
    if not hexstr or len(hexstr) % 2 != 0:
        return "<Неверный формат UCS2>"

    try:
        return bytes.fromhex(hexstr).decode('utf-16-be')
    except Exception as e:
        return "<Ошибка декодирования>"

def is_suspicious_sender(sender: str) -> bool:
    """Проверяет, содержит ли отправитель символы, опасные для веб-морды Olax F90"""
    if not isinstance(sender, str):
        return False
    # Символы, известные как вызывающие бутлуп: ? < > " ' & и другие control/HTML-опасные
    dangerous = {'?', '<', '>', '"', "'", '&', ';', '\\', '_', '\x00'}
    return any(c in dangerous for c in sender)

def fetch_messages(mem_store, modem_ip):
    """Загрузка сообщений с обработкой даты в форматах списка и строки"""
    url = f"http://{modem_ip}/reqproc/proc_get?cmd=sms_data_total&page=0&data_per_page=500&mem_store={mem_store}&tags=10&order_by=order+by+id+desc"

    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()

        # Очищаем текст от управляющих символов перед парсингом JSON
        safe_text = re.sub(r'[\x00-\x1F\x7F]', '?', response.text)
        data = json.loads(safe_text)

        msgs = []
        for m in data.get("messages", []):
            content = m.get("content", "")
            text_decoded = decode_ucs2(content)

            # === Обработка даты: поддержка строки и списка ===
            raw_date = m.get("date")
            dt_str = "N/A"
            if raw_date:
                try:
                    if isinstance(raw_date, str):
                        parts = [int(x.strip()) for x in raw_date.split(',') if x.strip()]
                    elif isinstance(raw_date, list):
                        parts = [int(x) for x in raw_date]
                    else:
                        parts = []

                    if len(parts) >= 7:
                        yy, mm, dd, hh, minute, ss, tz_q = parts[:7]
                        year = 2000 + yy if yy < 90 else 1900 + yy
                        dt_str = f"{dd:02d}.{mm:02d}.{year:04d} {hh:02d}:{minute:02d}:{ss:02d}"
                    else:
                        dt_str = "Недостаточно данных"
                except (ValueError, TypeError, IndexError) as e:
                    dt_str = "Ошибка даты"

            msgs.append({
                "id": m.get("id", "N/A"),
                "number": m.get("number", "N/A"),
                "date": dt_str,
                "text": text_decoded,
                "mem_store": mem_store,
                "store_name": MEM_STORE_NAMES.get(mem_store, "Unknown")
            })

        return msgs

    except requests.exceptions.RequestException as e:
        return []
    except json.JSONDecodeError as e:
        return []
    except Exception as e:
        return []

def delete_sms(msg_id, modem_ip):
    """Удаление сообщения с обработкой ошибок"""
    try:
        url = f"http://{modem_ip}/reqproc/proc_post?goformId=DELETE_SMS&msg_id={msg_id}"
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        return True
    except Exception as e:
        return False

MEM_STORE_NAMES = {
    0: "Теневое",
    1: "FLASH",
    2: "SIM"
}

class SMSManager(QWidget):
    def __init__(self):
        super().__init__()
        self.modem_ip = "192.168.100.1"
        self.messages = []
        self.setup_ui()

    def setup_ui(self):
        self.setWindowTitle("Olax SMS Manager")
        self.resize(800, 500)

        layout = QVBoxLayout(self)

        # Панель настроек
        settings_layout = QHBoxLayout()
        settings_layout.addWidget(QLabel("IP модема:"))
        self.ip_input = QLineEdit(self.modem_ip)
        settings_layout.addWidget(self.ip_input)
        settings_layout.addStretch()
        layout.addLayout(settings_layout)

        # Кнопки управления
        buttons_layout = QHBoxLayout()
        self.btn_refresh = QPushButton("🔄 Обновить")
        self.btn_delete_selected = QPushButton("🗑️ Удалить выбранные")
        self.btn_about = QPushButton("ℹ️ О программе")
        buttons_layout.addWidget(self.btn_refresh)
        buttons_layout.addWidget(self.btn_delete_selected)
        buttons_layout.addWidget(self.btn_about)
        buttons_layout.addStretch()
        layout.addLayout(buttons_layout)

        # Прогресс-бар
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)

        # Таблица сообщений
        self.table = QTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["ID", "Номер", "Дата", "Текст (кратко)", "Хранилище"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSortingEnabled(True)
        layout.addWidget(self.table)

        # Панель просмотра полного текста СМС
        layout.addWidget(QLabel("Текст выбранного сообщения:"))
        self.sms_detail = QTextEdit()
        self.sms_detail.setReadOnly(True)
        self.sms_detail.setMinimumHeight(120)
        layout.addWidget(self.sms_detail)

        # Ручное удаление (оставим — полезно)
        manual_layout = QHBoxLayout()
        manual_layout.addWidget(QLabel("ID для удаления (через запятую):"))
        self.input_id = QLineEdit()
        self.btn_delete_manual = QPushButton("Удалить вручную")
        manual_layout.addWidget(self.input_id)
        manual_layout.addWidget(self.btn_delete_manual)
        layout.addLayout(manual_layout)

        # Подключаем сигналы
        self.btn_refresh.clicked.connect(self.load_messages)
        self.btn_delete_selected.clicked.connect(self.delete_selected)
        self.btn_delete_manual.clicked.connect(self.delete_manual)
        self.btn_about.clicked.connect(self.show_about)
        self.table.itemSelectionChanged.connect(self.on_message_selected)

    def show_about(self):
        QMessageBox.about(self, "О программе",
            "<h3>Olax SMS Manager</h3>"
            "<p>Версия 1.1</p>"
            "<p>Утилита для безопасного просмотра и удаления SMS<br>"
            "на USB-модемах Olax F90 с повреждённой веб-мордой.</p>"
            "<p>Автор: FlowFS (Baksa60)<br>"
            "© 2025 — для тех, кто не боится лезть в HTTP-API</p>"
            "<p>Донат автору на ЮМани: 5599 0020 8712 0483"
        )

    def on_message_selected(self):
        """Отображение текста выбранного сообщения"""
        selected_rows = {index.row() for index in self.table.selectedIndexes()}
        if not selected_rows:
            self.sms_detail.setPlainText("")
            return

        # Берём первую выделенную строку (поддержка множественного — можно улучшить, но пока просто)
        row = next(iter(selected_rows))
        if 0 <= row < len(self.messages):
            msg = self.messages[row]
            self.sms_detail.setPlainText(
                f"ID: {msg.get('id', 'N/A')}\n"
                f"От: {msg.get('number', 'N/A')}\n"
                f"Дата: {msg.get('date', 'N/A')}\n"
                f"Хранилище: {msg.get('store_name', 'N/A')}\n"
                f"---\n"
                f"{msg.get('text', '')}"
            )
        else:
            self.sms_detail.setPlainText("")

    def load_messages(self):
        self.modem_ip = self.ip_input.text().strip()
        if not self.modem_ip:
            QMessageBox.warning(self, "Ошибка", "Введите IP-адрес модема!")
            return

        self.set_ui_enabled(False)
        self.progress_bar.setVisible(True)

        self.worker = SMSWorker('fetch', self.modem_ip)
        self.worker.progress.connect(self.progress_bar.setValue)
        self.worker.message.connect(self._dummy_log)  # заменяем лог на заглушку
        self.worker.finished.connect(self.on_messages_loaded)
        self.worker.error.connect(self.on_error)
        self.worker.start()

    def _dummy_log(self, message):
        """Заглушка — больше не пишем в интерфейс"""
        pass  # можно записывать в файл, если нужно, но не в UI

    def on_messages_loaded(self, messages):
        self.messages = messages
        self.progress_bar.setVisible(False)
        self.set_ui_enabled(True)

        self.table.setRowCount(len(messages))
        for row, msg in enumerate(messages):
            self.table.setItem(row, 0, QTableWidgetItem(str(msg["id"])))
            self.table.setItem(row, 1, QTableWidgetItem(msg["number"]))
            self.table.setItem(row, 2, QTableWidgetItem(msg["date"]))
            # Краткий текст (до 100 символов, с эллипсисом)
            short_text = (msg["text"][:97] + '...') if len(msg["text"]) > 100 else msg["text"]
            self.table.setItem(row, 3, QTableWidgetItem(short_text))
            self.table.setItem(row, 4, QTableWidgetItem(msg["store_name"]))

            # === Подсветка потенциально опасных SMS (по отправителю) ===
            if is_suspicious_sender(msg["number"]):
                color = QColor(255, 201, 14)  # золотистый (#FFC90E)
                for col in range(self.table.columnCount()):
                    item = self.table.item(row, col)
                    if item:
                        item.setBackground(QBrush(color))

        # Снимаем выделение и обнуляем детали
        self.table.clearSelection()
        self.sms_detail.setPlainText("Выберите сообщение в таблице")

    def delete_selected(self):
        selected_rows = set(index.row() for index in self.table.selectedIndexes())
        if not selected_rows:
            QMessageBox.warning(self, "Внимание", "Не выбрано ни одного сообщения!")
            return

        ids_to_delete = [self.messages[row]["id"] for row in selected_rows]
        self.confirm_and_delete(ids_to_delete, f"Удалить {len(ids_to_delete)} выбранных сообщений?")

    def delete_manual(self):
        text = self.input_id.text().strip()
        if not text:
            QMessageBox.warning(self, "Ошибка", "Введите ID сообщений!")
            return

        ids = [id_str.strip() for id_str in text.split(',')]
        invalid_ids = [id_str for id_str in ids if not id_str.isdigit()]
        if invalid_ids:
            QMessageBox.warning(self, "Ошибка", f"Некорректные ID: {', '.join(invalid_ids)}")
            return

        self.confirm_and_delete(ids, f"Удалить {len(ids)} сообщений по ID?")

    def confirm_and_delete(self, ids, message):
        reply = QMessageBox.question(
            self,
            "Подтверждение удаления",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.perform_deletion(ids)

    def perform_deletion(self, ids):
        self.set_ui_enabled(False)
        self.progress_bar.setVisible(True)

        self.worker = SMSWorker('delete', self.modem_ip, ids=ids)
        self.worker.progress.connect(self.progress_bar.setValue)
        self.worker.message.connect(self._dummy_log)
        self.worker.finished.connect(lambda _: [self.progress_bar.setVisible(False), self.set_ui_enabled(True), self.load_messages()])
        self.worker.error.connect(self.on_error)
        self.worker.start()

    def set_ui_enabled(self, enabled):
        for widget in [
            self.btn_refresh,
            self.btn_delete_selected,
            self.btn_delete_manual,
            self.table,
            self.ip_input,
            self.input_id
        ]:
            widget.setEnabled(enabled)

    def on_error(self, error_message):
        self.progress_bar.setVisible(False)
        self.set_ui_enabled(True)
        QMessageBox.critical(self, "Ошибка", f"Произошла ошибка:\n{error_message}")

if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle('Fusion')

    # === Загрузка иконки — с fallback ===
    icon = QIcon()
    possible_paths = [
        "sms_manager.ico",  # рядом с .py
    ]
    if getattr(sys, 'frozen', False):
        # Запуск из EXE
        possible_paths.insert(0, os.path.join(sys._MEIPASS, "sms_manager.ico"))

    for path in possible_paths:
        if os.path.isfile(path):
            icon = QIcon(path)
            break

    if not icon.isNull():
        app.setWindowIcon(icon)

    window = SMSManager()
    window.show()
    sys.exit(app.exec())
