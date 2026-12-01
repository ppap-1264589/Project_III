from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi import UploadFile
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.input_schema import HEADER_ROW
from app.routes import excel


class ExcelPreviewTests(unittest.TestCase):
    def setUp(self):
        sample = Path(__file__).resolve().parents[2] / "Mẫu Excel nhập dữ liệu TKB.xlsx"
        self.workbook = load_workbook(sample)
        self.addCleanup(self.workbook.close)

    def preview(self):
        content = BytesIO()
        self.workbook.save(content)
        content.seek(0)
        return excel.preview_input(UploadFile(content, filename="sample.xlsx"))

    def test_invalid_inputs_report_exact_excel_rows_without_accessing_database(self):
        first = HEADER_ROW + 1
        classes = self.workbook["Lop"]
        classes.insert_rows(first)
        classes.cell(first + 1, 3, "6A")
        slots = self.workbook["KhungGio"]
        slots.insert_rows(first)
        slots.cell(first + 1, 2, "Thứ Tám")
        slots.cell(first + 1, 7, -1)
        slots.cell(first + 2, 7, 0.5)
        with patch.object(excel, "SessionLocal") as sessions:
            result = self.preview()
            sessions.assert_not_called()
        self.assertFalse(result["valid"])
        self.assertIsNone(result["preview_id"])
        self.assertEqual(
            {(e["code"], e["sheet"], e["row"], e["column"]) for e in result["errors"]},
            {
                ("INVALID_CLASS_GRADE", "Lop", first + 1, "khoi"),
                ("INVALID_WEEKDAY", "KhungGio", first + 1, "thu"),
                ("INVALID_SLOT_BREAK", "KhungGio", first + 1, "nghi_sau_tiet_phut"),
                ("INVALID_SLOT_BREAK", "KhungGio", first + 2, "nghi_sau_tiet_phut"),
            },
        )

    def test_sample_workbook_has_a_valid_preview(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        self.addCleanup(excel.clear_previews)
        Base.metadata.create_all(engine)
        with patch.object(excel, "SessionLocal", sessionmaker(bind=engine)):
            result = self.preview()
        self.assertTrue(result["valid"], result["errors"])
        self.assertIsNotNone(result["preview_id"])

    def test_teacher_subjects_and_slot_time_bounds_are_validated(self):
        first = HEADER_ROW + 1
        gv_mon = self.workbook["GV_Mon"]
        gv_mon.cell(first, 1, "UNKNOWN-TCH")
        gv_mon.cell(first, 2, "UNKNOWN-SUB")
        slots = self.workbook["KhungGio"]
        slots.cell(first, 5, "25:99")
        slots.cell(first + 1, 6, -15)
        with patch.object(excel, "SessionLocal") as sessions:
            result = self.preview()
            sessions.assert_not_called()
        self.assertFalse(result["valid"])
        codes = {(e["code"], e["sheet"], e["row"], e["column"]) for e in result["errors"]}
        self.assertIn(("UNKNOWN_TEACHER", "GV_Mon", first, "giao_vien_id"), codes)
        self.assertIn(("UNKNOWN_SUBJECT", "GV_Mon", first, "mon_id"), codes)
        self.assertIn(("INVALID_SLOT_TIME", "KhungGio", first, "gio_bat_dau"), codes)
        self.assertIn(("INVALID_SLOT_TIME", "KhungGio", first + 1, "gio_bat_dau"), codes)


if __name__ == "__main__":
    unittest.main()
