"""
Bước A2.a & A2.b: Làm sạch Unicode NFC, chuẩn hoá Chương/Bài theo Mục lục chính thức
SGK Kết nối tri thức (Lớp 6–12), chia đoạn (chunking) theo cấu trúc sách, và gộp chung
với kho 811 câu hỏi Excel thành 1 file JSONL chuẩn duy nhất (`chunks_all.jsonl`).

Chạy được ngay với các lớp đã OCR (ví dụ Lớp 10–12); sau này khi OCR thêm KHTN 6–9,
chỉ cần chạy lại đúng 1 lệnh này để tự động cập nhật đủ 7 lớp.
"""

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

import openpyxl


# ==============================================================================
# 1. BẢNG MỤC LỤC CHÍNH THỨC (CHƯƠNG & BÀI THEO SỐ TRANG SÁCH)
#    Giúp chuẩn hoá 100% metadata Chương/Bài cho mọi trang OCR.
# ==============================================================================
OFFICIAL_TOC = {
    6: [
        (13, "Chương I: Mở đầu về Khoa học tự nhiên", "Bài 3: Sử dụng kính lúp"),
        (15, "Chương I: Mở đầu về Khoa học tự nhiên", "Bài 4: Sử dụng kính hiển vi quang học"),
        (64, "Chương V: Tế bào", "Bài 18: Tế bào – Đơn vị cơ bản của sự sống"),
        (67, "Chương V: Tế bào", "Bài 19: Cấu tạo và chức năng các thành phần của tế bào"),
        (70, "Chương V: Tế bào", "Bài 20: Sự lớn lên và sinh sản của tế bào"),
        (73, "Chương V: Tế bào", "Bài 21: Thực hành: Quan sát và phân biệt một số loại tế bào"),
        (75, "Chương VI: Từ tế bào đến cơ thể", "Bài 22: Cơ thể sinh vật"),
        (79, "Chương VI: Từ tế bào đến cơ thể", "Bài 23: Tổ chức cơ thể đa bào"),
        (83, "Chương VI: Từ tế bào đến cơ thể", "Bài 24: Thực hành: Quan sát và mô tả cơ thể đơn bào, cơ thể đa bào"),
        (86, "Chương VII: Đa dạng thế giới sống", "Bài 25: Hệ thống phân loại sinh vật"),
        (90, "Chương VII: Đa dạng thế giới sống", "Bài 26: Khoá lưỡng phân"),
        (92, "Chương VII: Đa dạng thế giới sống", "Bài 27: Vi khuẩn"),
        (96, "Chương VII: Đa dạng thế giới sống", "Bài 28: Thực hành: Làm sữa chua và quan sát vi khuẩn"),
        (98, "Chương VII: Đa dạng thế giới sống", "Bài 29: Virus"),
        (102, "Chương VII: Đa dạng thế giới sống", "Bài 30: Nguyên sinh vật"),
        (106, "Chương VII: Đa dạng thế giới sống", "Bài 31: Thực hành: Quan sát nguyên sinh vật"),
        (108, "Chương VII: Đa dạng thế giới sống", "Bài 32: Nấm"),
        (112, "Chương VII: Đa dạng thế giới sống", "Bài 33: Thực hành: Quan sát các loại nấm"),
        (115, "Chương VII: Đa dạng thế giới sống", "Bài 34: Thực vật"),
        (123, "Chương VII: Đa dạng thế giới sống", "Bài 35: Thực hành: Quan sát và phân biệt một số nhóm thực vật"),
        (125, "Chương VII: Đa dạng thế giới sống", "Bài 36: Động vật"),
        (133, "Chương VII: Đa dạng thế giới sống", "Bài 37: Thực hành: Quan sát và nhận biết một số nhóm động vật ngoài thiên nhiên"),
        (135, "Chương VII: Đa dạng thế giới sống", "Bài 38: Đa dạng sinh học"),
        (139, "Chương VII: Đa dạng thế giới sống", "Bài 39: Tìm hiểu sinh vật ngoài thiên nhiên"),
    ],
    7: [
        (99, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 21: Khái quát về trao đổi chất và chuyển hoá năng lượng"),
        (101, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 22: Quang hợp ở thực vật"),
        (104, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 23: Một số yếu tố ảnh hưởng đến quang hợp"),
        (108, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 24: Thực hành: Chứng minh quang hợp ở cây xanh"),
        (111, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 25: Hô hấp tế bào"),
        (113, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 26: Một số yếu tố ảnh hưởng đến hô hấp tế bào"),
        (116, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 27: Thực hành: Hô hấp tế bào ở thực vật"),
        (118, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 28: Trao đổi khí ở sinh vật"),
        (122, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 29: Vai trò của nước và các chất dinh dưỡng đối với cơ thể sinh vật"),
        (127, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 30: Trao đổi nước và chất dinh dưỡng ở thực vật"),
        (131, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 31: Trao đổi nước và chất dinh dưỡng ở động vật"),
        (136, "Chương VII: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 32: Thực hành: Chứng minh thân vận chuyển nước và lá thoát hơi nước"),
        (138, "Chương VIII: Cảm ứng ở sinh vật", "Bài 33: Cảm ứng ở sinh vật và tập tính ở động vật"),
        (141, "Chương VIII: Cảm ứng ở sinh vật", "Bài 34: Vận dụng hiện tượng cảm ứng ở sinh vật vào thực tiễn"),
        (145, "Chương VIII: Cảm ứng ở sinh vật", "Bài 35: Thực hành: Cảm ứng ở sinh vật"),
        (148, "Chương IX: Sinh trưởng và phát triển ở sinh vật", "Bài 36: Khái quát về sinh trưởng và phát triển ở sinh vật"),
        (151, "Chương IX: Sinh trưởng và phát triển ở sinh vật", "Bài 37: Ứng dụng sinh trưởng và phát triển ở sinh vật vào thực tiễn"),
        (156, "Chương IX: Sinh trưởng và phát triển ở sinh vật", "Bài 38: Thực hành: Quan sát, mô tả sự sinh trưởng và phát triển ở một số sinh vật"),
        (158, "Chương X: Sinh sản ở sinh vật", "Bài 39: Sinh sản vô tính ở sinh vật"),
        (164, "Chương X: Sinh sản ở sinh vật", "Bài 40: Sinh sản hữu tính ở sinh vật"),
        (169, "Chương X: Sinh sản ở sinh vật", "Bài 41: Một số yếu tố ảnh hưởng và điều hoà, điều khiển sinh sản ở sinh vật"),
        (173, "Chương X: Sinh sản ở sinh vật", "Bài 42: Cơ thể sinh vật là một thể thống nhất"),
    ],
    8: [
        (123, "Chương 7: Sinh học cơ thể người", "Bài 30: Khái quát về cơ thể người"),
        (125, "Chương 7: Sinh học cơ thể người", "Bài 31: Hệ vận động ở người"),
        (128, "Chương 7: Sinh học cơ thể người", "Bài 32: Dinh dưỡng và tiêu hoá ở người"),
        (135, "Chương 7: Sinh học cơ thể người", "Bài 33: Máu và hệ tuần hoàn của cơ thể người"),
        (142, "Chương 7: Sinh học cơ thể người", "Bài 34: Hệ hô hấp ở người"),
        (146, "Chương 7: Sinh học cơ thể người", "Bài 35: Hệ bài tiết ở người"),
        (150, "Chương 7: Sinh học cơ thể người", "Bài 36: Điều hoà môi trường trong của cơ thể người"),
        (152, "Chương 7: Sinh học cơ thể người", "Bài 37: Hệ thần kinh và các giác quan ở người"),
        (157, "Chương 7: Sinh học cơ thể người", "Bài 38: Hệ nội tiết ở người"),
        (160, "Chương 7: Sinh học cơ thể người", "Bài 39: Da và điều hoà thân nhiệt ở người"),
        (165, "Chương 7: Sinh học cơ thể người", "Bài 40: Sinh sản ở người"),
        (170, "Chương 8: Sinh vật và môi trường", "Bài 41: Môi trường và các nhân tố sinh thái"),
        (174, "Chương 8: Sinh vật và môi trường", "Bài 42: Quần thể sinh vật"),
        (177, "Chương 8: Sinh vật và môi trường", "Bài 43: Quần xã sinh vật"),
        (180, "Chương 8: Sinh vật và môi trường", "Bài 44: Hệ sinh thái"),
        (185, "Chương 8: Sinh vật và môi trường", "Bài 45: Sinh quyển"),
        (188, "Chương 8: Sinh vật và môi trường", "Bài 46: Cân bằng tự nhiên"),
        (191, "Chương 8: Sinh vật và môi trường", "Bài 47: Bảo vệ môi trường"),
    ],
    9: [
        (159, "Chương 11: Di truyền học Mendel. Cơ sở phân tử của hiện tượng di truyền", "Bài 36: Khái quát về di truyền học"),
        (162, "Chương 11: Di truyền học Mendel. Cơ sở phân tử của hiện tượng di truyền", "Bài 37: Các quy luật di truyền của Mendel"),
        (166, "Chương 11: Di truyền học Mendel. Cơ sở phân tử của hiện tượng di truyền", "Bài 38: Nucleic acid và gene"),
        (170, "Chương 11: Di truyền học Mendel. Cơ sở phân tử của hiện tượng di truyền", "Bài 39: Tái bản DNA và phiên mã tạo RNA"),
        (173, "Chương 11: Di truyền học Mendel. Cơ sở phân tử của hiện tượng di truyền", "Bài 40: Dịch mã và mối quan hệ từ gene đến tính trạng"),
        (178, "Chương 11: Di truyền học Mendel. Cơ sở phân tử của hiện tượng di truyền", "Bài 41: Đột biến gene"),
        (181, "Chương 12: Di truyền nhiễm sắc thể", "Bài 42: Nhiễm sắc thể và bộ nhiễm sắc thể"),
        (186, "Chương 12: Di truyền nhiễm sắc thể", "Bài 43: Nguyên phân và giảm phân"),
        (191, "Chương 12: Di truyền nhiễm sắc thể", "Bài 44: Nhiễm sắc thể giới tính và cơ chế xác định giới tính"),
        (194, "Chương 12: Di truyền nhiễm sắc thể", "Bài 45: Di truyền liên kết"),
        (197, "Chương 12: Di truyền nhiễm sắc thể", "Bài 46: Đột biến nhiễm sắc thể"),
        (201, "Chương 13: Di truyền học với con người và đời sống", "Bài 47: Di truyền học với con người"),
        (207, "Chương 13: Di truyền học với con người và đời sống", "Bài 48: Ứng dụng công nghệ di truyền vào đời sống"),
        (211, "Chương 14: Tiến hoá", "Bài 49: Khái niệm tiến hoá và các hình thức chọn lọc"),
        (214, "Chương 14: Tiến hoá", "Bài 50: Cơ chế tiến hoá"),
        (219, "Chương 14: Tiến hoá", "Bài 51: Sự phát sinh và phát triển sự sống trên Trái Đất"),
    ],
    10: [
        (5, "Phần Mở đầu", "Bài 1: Giới thiệu khái quát môn Sinh học"),
        (12, "Phần Mở đầu", "Bài 2: Phương pháp nghiên cứu và học tập môn Sinh học"),
        (18, "Phần Mở đầu", "Bài 3: Các cấp độ tổ chức của thế giới sống"),
        (23, "Chương 1: Thành phần hoá học của tế bào", "Bài 4: Các nguyên tố hoá học và nước"),
        (28, "Chương 1: Thành phần hoá học của tế bào", "Bài 5: Các phân tử sinh học"),
        (41, "Chương 1: Thành phần hoá học của tế bào", "Bài 6: Thực hành: Nhận biết một số phân tử sinh học"),
        (44, "Chương 2: Cấu trúc tế bào", "Bài 7: Tế bào nhân sơ"),
        (48, "Chương 2: Cấu trúc tế bào", "Bài 8: Tế bào nhân thực"),
        (61, "Chương 2: Cấu trúc tế bào", "Bài 9: Thực hành: Quan sát tế bào"),
        (64, "Chương 3: Trao đổi chất qua màng và truyền tin tế bào", "Bài 10: Trao đổi chất qua màng tế bào"),
        (71, "Chương 3: Trao đổi chất qua màng và truyền tin tế bào", "Bài 11: Thực hành: Thí nghiệm co và phản co nguyên sinh"),
        (73, "Chương 3: Trao đổi chất qua màng và truyền tin tế bào", "Bài 12: Truyền tin tế bào"),
        (78, "Chương 4: Chuyển hoá năng lượng trong tế bào", "Bài 13: Khái quát về chuyển hoá vật chất và năng lượng"),
        (85, "Chương 4: Chuyển hoá năng lượng trong tế bào", "Bài 14: Phân giải và tổng hợp các chất trong tế bào"),
        (94, "Chương 4: Chuyển hoá năng lượng trong tế bào", "Bài 15: Thực hành: Thí nghiệm phân tích ảnh hưởng của một số yếu tố đến hoạt tính của enzyme"),
        (97, "Chương 5: Chu kì tế bào và phân bào", "Bài 16: Chu kì tế bào và nguyên phân"),
        (104, "Chương 5: Chu kì tế bào và phân bào", "Bài 17: Giảm phân"),
        (108, "Chương 5: Chu kì tế bào và phân bào", "Bài 18: Thực hành: Làm và quan sát tiêu bản quá trình nguyên phân và giảm phân"),
        (110, "Chương 5: Chu kì tế bào và phân bào", "Bài 19: Công nghệ tế bào"),
        (116, "Chương 6: Sinh học vi sinh vật", "Bài 20: Sự đa dạng và phương pháp nghiên cứu vi sinh vật"),
        (122, "Chương 6: Sinh học vi sinh vật", "Bài 21: Trao đổi chất, sinh trưởng và sinh sản ở vi sinh vật"),
        (131, "Chương 6: Sinh học vi sinh vật", "Bài 22: Vai trò và ứng dụng của vi sinh vật"),
        (138, "Chương 6: Sinh học vi sinh vật", "Bài 23: Thực hành: Một số phương pháp nghiên cứu vi sinh vật thông dụng"),
        (141, "Chương 7: Virus", "Bài 24: Khái quát về virus"),
        (145, "Chương 7: Virus", "Bài 25: Một số bệnh do virus và các thành tựu nghiên cứu ứng dụng virus"),
        (155, "Chương 7: Virus", "Bài 26: Thực hành: Điều tra một số bệnh do virus và tuyên truyền phòng chống bệnh"),
        (158, "Phụ lục", "Giải thích một số thuật ngữ dùng trong sách"),
    ],
    11: [
        (5, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 1: Khái quát về trao đổi chất và chuyển hoá năng lượng"),
        (9, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 2: Trao đổi nước và khoáng ở thực vật"),
        (21, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 3: Thực hành: Trao đổi nước và khoáng ở thực vật"),
        (26, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 4: Quang hợp ở thực vật"),
        (35, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 5: Thực hành: Quang hợp ở thực vật"),
        (38, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 6: Hô hấp ở thực vật"),
        (44, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 7: Thực hành: Hô hấp ở thực vật"),
        (46, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 8: Dinh dưỡng và tiêu hoá ở động vật"),
        (54, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 9: Hô hấp ở động vật"),
        (61, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 10: Tuần hoàn ở động vật"),
        (69, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 11: Thực hành: Một số thí nghiệm về hệ tuần hoàn"),
        (72, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 12: Miễn dịch ở động vật"),
        (80, "Chương 1: Trao đổi chất và chuyển hoá năng lượng ở sinh vật", "Bài 13: Bài tiết và cân bằng nội môi"),
        (88, "Chương 2: Cảm ứng ở sinh vật", "Bài 14: Khái quát về cảm ứng ở sinh vật"),
        (90, "Chương 2: Cảm ứng ở sinh vật", "Bài 15: Cảm ứng ở thực vật"),
        (97, "Chương 2: Cảm ứng ở sinh vật", "Bài 16: Thực hành: Cảm ứng ở thực vật"),
        (100, "Chương 2: Cảm ứng ở sinh vật", "Bài 17: Cảm ứng ở động vật"),
        (115, "Chương 2: Cảm ứng ở sinh vật", "Bài 18: Tập tính động vật"),
        (125, "Chương 3: Sinh trưởng và phát triển ở sinh vật", "Bài 19: Khái quát về sinh trưởng và phát triển ở sinh vật"),
        (129, "Chương 3: Sinh trưởng và phát triển ở sinh vật", "Bài 20: Sinh trưởng và phát triển ở thực vật"),
        (141, "Chương 3: Sinh trưởng và phát triển ở sinh vật", "Bài 21: Thực hành: Bấm ngọn, tỉa cành, tính tuổi cây"),
        (145, "Chương 3: Sinh trưởng và phát triển ở sinh vật", "Bài 22: Sinh trưởng và phát triển ở động vật"),
        (153, "Chương 3: Sinh trưởng và phát triển ở sinh vật", "Bài 23: Thực hành: Quan sát quá trình biến thái ở động vật"),
        (156, "Chương 4: Sinh sản ở sinh vật", "Bài 24: Khái quát về sinh sản ở sinh vật"),
        (159, "Chương 4: Sinh sản ở sinh vật", "Bài 25: Sinh sản ở thực vật"),
        (167, "Chương 4: Sinh sản ở sinh vật", "Bài 26: Thực hành: Nhân giống vô tính và thụ phấn cho cây"),
        (170, "Chương 4: Sinh sản ở sinh vật", "Bài 27: Sinh sản ở động vật"),
        (183, "Chương 5: Mối quan hệ giữa các quá trình sinh lí và ngành nghề", "Bài 28: Mối quan hệ giữa các quá trình sinh lí trong cơ thể sinh vật"),
        (185, "Chương 5: Mối quan hệ giữa các quá trình sinh lí và ngành nghề", "Bài 29: Một số ngành nghề liên quan đến sinh học cơ thể"),
        (187, "Phụ lục", "Giải thích một số thuật ngữ dùng trong sách"),
    ],
    12: [
        (5, "Chương 1: Di truyền phân tử", "Bài 1: DNA và cơ chế tái bản DNA"),
        (9, "Chương 1: Di truyền phân tử", "Bài 2: Gene, quá trình truyền đạt thông tin di truyền và hệ gene"),
        (18, "Chương 1: Di truyền phân tử", "Bài 3: Điều hoà biểu hiện gene"),
        (23, "Chương 1: Di truyền phân tử", "Bài 4: Đột biến gene"),
        (27, "Chương 1: Di truyền phân tử", "Bài 5: Công nghệ di truyền"),
        (34, "Chương 1: Di truyền phân tử", "Bài 6: Thực hành: Tách chiết DNA"),
        (36, "Chương 2: Di truyền nhiễm sắc thể", "Bài 7: Cấu trúc và chức năng của nhiễm sắc thể"),
        (40, "Chương 2: Di truyền nhiễm sắc thể", "Bài 8: Học thuyết di truyền của Mendel"),
        (46, "Chương 2: Di truyền nhiễm sắc thể", "Bài 9: Mở rộng học thuyết Mendel"),
        (50, "Chương 2: Di truyền nhiễm sắc thể", "Bài 10: Di truyền giới tính và di truyền liên kết với giới tính"),
        (54, "Chương 2: Di truyền nhiễm sắc thể", "Bài 11: Liên kết gene và hoán vị gene"),
        (60, "Chương 2: Di truyền nhiễm sắc thể", "Bài 12: Đột biến nhiễm sắc thể"),
        (68, "Chương 2: Di truyền nhiễm sắc thể", "Bài 13: Di truyền học người và di truyền y học"),
        (75, "Chương 2: Di truyền nhiễm sắc thể", "Bài 14: Thực hành: Quan sát một số dạng đột biến nhiễm sắc thể"),
        (78, "Chương 3: Mở rộng học thuyết di truyền nhiễm sắc thể", "Bài 15: Di truyền gene ngoài nhân"),
        (83, "Chương 3: Mở rộng học thuyết di truyền nhiễm sắc thể", "Bài 16: Tương tác giữa kiểu gene với môi trường và thành tựu chọn giống"),
        (88, "Chương 3: Mở rộng học thuyết di truyền nhiễm sắc thể", "Bài 17: Thực hành: Thí nghiệm về thường biến ở cây trồng"),
        (91, "Chương 4: Di truyền quần thể", "Bài 18: Di truyền quần thể"),
        (97, "Chương 5: Bằng chứng và các học thuyết tiến hoá", "Bài 19: Các bằng chứng tiến hoá"),
        (101, "Chương 5: Bằng chứng và các học thuyết tiến hoá", "Bài 20: Quan niệm của Darwin về chọn lọc tự nhiên và hình thành loài"),
        (106, "Chương 5: Bằng chứng và các học thuyết tiến hoá", "Bài 21: Học thuyết tiến hoá tổng hợp hiện đại"),
        (113, "Chương 5: Bằng chứng và các học thuyết tiến hoá", "Bài 22: Tiến hoá lớn và quá trình phát sinh chủng loại"),
        (122, "Chương 6: Môi trường và sinh thái học quần thể", "Bài 23: Môi trường và các nhân tố sinh thái"),
        (128, "Chương 6: Môi trường và sinh thái học quần thể", "Bài 24: Sinh thái học quần thể"),
        (138, "Chương 6: Môi trường và sinh thái học quần thể", "Bài 25: Thực hành: Xác định khu vực phân bố, kiểu phân bố và kích thước quần thể"),
        (141, "Chương 7: Sinh thái học quần xã", "Bài 26: Quần xã sinh vật"),
        (150, "Chương 7: Sinh thái học quần xã", "Bài 27: Thực hành: Tìm hiểu một số đặc trưng cơ bản của quần xã"),
        (152, "Chương 7: Sinh thái học quần xã", "Bài 28: Hệ sinh thái"),
        (155, "Chương 7: Sinh thái học quần xã", "Bài 29: Trao đổi vật chất và chuyển hoá năng lượng trong hệ sinh thái"),
        (161, "Chương 7: Sinh thái học quần xã", "Bài 30: Diễn thế"),
        (165, "Chương 7: Sinh thái học quần xã", "Bài 31: Sinh quyển, khu sinh học và chu trình sinh – địa – hoá"),
        (172, "Chương 7: Sinh thái học quần xã", "Bài 32: Thực hành: Thiết kế một hệ sinh thái nhân tạo"),
        (175, "Chương 8: Sinh thái học phục hồi, bảo tồn và phát triển bền vững", "Bài 33: Sinh thái học phục hồi và bảo tồn đa dạng sinh vật"),
        (180, "Chương 8: Sinh thái học phục hồi, bảo tồn và phát triển bền vững", "Bài 34: Phát triển bền vững"),
        (188, "Chương 8: Sinh thái học phục hồi, bảo tồn và phát triển bền vững", "Bài 35: Dự án: Tìm hiểu thực trạng bảo tồn sinh thái tại địa phương"),
        (194, "Phụ lục", "Giải thích một số thuật ngữ dùng trong sách"),
    ],
}

# Độ lệch giữa số trang PDF và số trang in trên sách (pdf_page - book_page)
PDF_OFFSETS = {6: 1, 7: 1, 8: 1, 9: 1, 10: 1, 11: 1, 12: 2}


def clean_nfc(text: str) -> str:
    text = unicodedata.normalize("NFC", str(text or ""))
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def lookup_official_chapter_lesson(lop: int, book_page: int) -> tuple[str, str]:
    toc = OFFICIAL_TOC.get(lop, [])
    chuong, bai = "", ""
    for start_p, ch, b in toc:
        if book_page >= start_p:
            chuong, bai = ch, b
        else:
            break
    return chuong, bai


def split_markdown_smart(text: str, max_chars: int = 1600, overlap_chars: int = 180) -> list[str]:
    """
    Chia văn bản Markdown theo khối tự nhiên (tiêu đề / đoạn văn / bảng) để không cắt ngang
    bảng biểu hoặc giữa câu; mỗi chunk dài khoảng 800–1600 ký tự (~180–350 từ).
    """
    text = clean_nfc(text)
    if len(text) <= max_chars:
        return [text] if text else []

    # Tách thành các block (giữ nguyên bảng Markdown liền mạch trong 1 block)
    raw_blocks = re.split(r"\n\s*\n", text)
    blocks = [b.strip() for b in raw_blocks if b.strip()]

    chunks: list[str] = []
    cur_parts: list[str] = []
    cur_len = 0

    for blk in blocks:
        blk_len = len(blk)
        # Nếu block quá lớn (> max_chars) và không phải bảng Markdown -> tách theo câu
        if blk_len > max_chars and not blk.lstrip().startswith("|"):
            if cur_parts:
                chunks.append("\n\n".join(cur_parts))
                cur_parts, cur_len = [], 0
            sentences = re.split(r"(?<=[\.\!\?])\s+", blk)
            buf = ""
            for s in sentences:
                if len(buf) + len(s) + 1 <= max_chars:
                    buf = (buf + " " + s).strip()
                else:
                    if buf:
                        chunks.append(buf)
                    buf = s
            if buf:
                cur_parts = [buf]
                cur_len = len(buf)
            continue

        if cur_len + blk_len + 2 <= max_chars:
            cur_parts.append(blk)
            cur_len += blk_len + 2
        else:
            if cur_parts:
                chunk_text = "\n\n".join(cur_parts)
                chunks.append(chunk_text)
                # Giữ 1 đoạn overlap ngắn ở đầu chunk tiếp theo để giữ ngữ cảnh
                tail = chunk_text[-overlap_chars:].strip()
                if "\n" in tail:
                    tail = tail.split("\n", 1)[-1].strip()
                cur_parts = [tail, blk] if tail and not blk.startswith("#") else [blk]
                cur_len = sum(len(x) for x in cur_parts) + 2
            else:
                cur_parts = [blk]
                cur_len = blk_len

    if cur_parts:
        chunks.append("\n\n".join(cur_parts))

    return [c for c in chunks if len(c.strip()) >= 30]


def build_theory_chunks(ocr_dir: Path, max_chars: int, overlap_chars: int) -> list[dict]:
    chunks: list[dict] = []
    jsonl_files = sorted(ocr_dir.glob("SGK_Lop_*_OCR*.jsonl"))
    # Nếu có nhiều bản cùng 1 lớp (ví dụ v3), ưu tiên bản mới nhất
    latest_by_lop: dict[int, Path] = {}
    for fp in jsonl_files:
        m = re.search(r"SGK_Lop_(\d+)_OCR", fp.name)
        if m:
            lop = int(m.group(1))
            if lop not in latest_by_lop or fp.stat().st_mtime > latest_by_lop[lop].stat().st_mtime:
                latest_by_lop[lop] = fp

    for lop in sorted(latest_by_lop.keys()):
        fp = latest_by_lop[lop]
        offset = PDF_OFFSETS.get(lop, 1)
        with open(fp, encoding="utf-8") as f:
            records = [json.loads(line) for line in f if line.strip()]

        for rec in records:
            pdf_p = int(rec.get("pdf_page", 0))
            if pdf_p <= offset + 3:  # Bỏ trang bìa, lời nói đầu, mục lục
                continue

            book_p = pdf_p - offset
            chuong, bai = lookup_official_chapter_lesson(lop, book_p)
            if not bai:
                # Bỏ qua trang không thuộc phần Sinh học (ví dụ Lý/Hoá ở KHTN 6–9)
                if lop in (6, 7, 8, 9):
                    continue
                chuong = clean_nfc(rec.get("chuong", ""))
                bai = clean_nfc(rec.get("bai", ""))

            body = clean_nfc(rec.get("noi_dung", ""))
            if len(body) < 30:
                continue

            parts = split_markdown_smart(body, max_chars=max_chars, overlap_chars=overlap_chars)
            for idx, part in enumerate(parts, start=1):
                header_prefix = f"[{rec.get('nguon', f'SGK Sinh học {lop}')} | {chuong} | {bai} | Trang {book_p}]\n"
                chunks.append(
                    {
                        "chunk_id": f"TH_L{lop}_P{book_p:03d}_C{idx:02d}",
                        "loai_du_lieu": "ly_thuyet",
                        "mon": clean_nfc(rec.get("mon", "Sinh học")),
                        "bo_sach": clean_nfc(rec.get("bo_sach", "Kết nối tri thức với cuộc sống")),
                        "lop": lop,
                        "chuong": chuong,
                        "bai": bai,
                        "trang": str(book_p),
                        "dang_cau_hoi": "",
                        "muc_do": "",
                        "duong_dan_anh": "",
                        "link_anh_drive": "",
                        "nguon": clean_nfc(rec.get("nguon", "")),
                        "text": header_prefix + part,
                    }
                )
    return chunks


def build_qa_chunks(excel_path: Path) -> list[dict]:
    wb = openpyxl.load_workbook(str(excel_path), data_only=True)
    # Tự tìm sheet dữ liệu (TongHop_811Mau hoặc TongHop_841Mau)
    data_sheet = next((s for s in wb.sheetnames if s.startswith("TongHop")), wb.sheetnames[-1])
    ws = wb[data_sheet]
    headers = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
    col = {h: idx + 1 for idx, h in enumerate(headers)}

    chunks: list[dict] = []
    for r in range(2, ws.max_row + 1):
        stt = ws.cell(r, col["STT"]).value
        lop = ws.cell(r, col["Lớp"]).value
        if lop is None:
            continue
        lop = int(lop)
        mon = clean_nfc(ws.cell(r, col["Môn"]).value)
        bo_sach = clean_nfc(ws.cell(r, col["Bộ sách"]).value)
        chuong = clean_nfc(ws.cell(r, col["Chương"]).value)
        bai = clean_nfc(ws.cell(r, col["Bài"]).value)
        trang = clean_nfc(ws.cell(r, col["Trang"]).value)
        dang = clean_nfc(ws.cell(r, col["Dạng câu hỏi"]).value)
        muc_do = clean_nfc(ws.cell(r, col["Mức độ"]).value)
        nguon = clean_nfc(ws.cell(r, col["Tên nguồn"]).value)
        img_cell = ws.cell(r, col["Đường dẫn ảnh"])
        img_path = clean_nfc(img_cell.value)
        img_url = img_cell.hyperlink.target if (img_cell.hyperlink and img_cell.hyperlink.target) else ""

        cau_hoi = clean_nfc(ws.cell(r, col["Câu hỏi"]).value)
        phuong_an = clean_nfc(ws.cell(r, col["Các phương án"]).value)
        dap_an = clean_nfc(ws.cell(r, col["Đáp án đúng"]).value)
        giai_thich = clean_nfc(ws.cell(r, col["Giải thích ngắn"]).value)
        vung = clean_nfc(ws.cell(r, col["Vùng hoặc đối tượng liên quan"]).value)
        tri_thuc = clean_nfc(ws.cell(r, col["Tri thức gợi ý"]).value)

        text_parts = [
            f"[Câu hỏi {dang} | Mức độ: {muc_do} | Lớp {lop} | {chuong} | {bai} | Trang {trang}]",
            f"Nguồn: {nguon}",
            f"Câu hỏi: {cau_hoi}",
        ]
        if phuong_an and phuong_an != "—":
            text_parts.append(f"Các phương án: {phuong_an}")
        text_parts.append(f"Đáp án đúng: {dap_an}")
        if giai_thich:
            text_parts.append(f"Giải thích: {giai_thich}")
        if vung:
            text_parts.append(f"Chi tiết hình ảnh: {vung}")
        if tri_thuc:
            text_parts.append(f"Tri thức liên quan: {tri_thuc}")

        chunks.append(
            {
                "chunk_id": f"QA_L{lop}_{int(stt):04d}",
                "loai_du_lieu": "cau_hoi",
                "mon": mon,
                "bo_sach": bo_sach,
                "lop": lop,
                "chuong": chuong,
                "bai": bai,
                "trang": trang,
                "dang_cau_hoi": dang,
                "muc_do": muc_do,
                "duong_dan_anh": img_path,
                "link_anh_drive": img_url,
                "nguon": nguon,
                "text": "\n".join(text_parts),
            }
        )
    return chunks


def main():
    parser = argparse.ArgumentParser(description="Chia chunk & xuất JSONL chuẩn A2 từ OCR + Excel câu hỏi")
    parser.add_argument("--ocr-dir", type=Path, required=True, help="Thư mục chứa các file SGK_Lop_*_OCR.jsonl")
    parser.add_argument("--qa-excel", type=Path, required=True, help="Đường dẫn file Excel 811 câu hỏi")
    parser.add_argument("--out-jsonl", type=Path, default=Path("chunks_all.jsonl"), help="File JSONL đầu ra")
    parser.add_argument("--max-chars", type=int, default=1600, help="Độ dài tối đa mỗi chunk lý thuyết (ký tự)")
    parser.add_argument("--overlap", type=int, default=180, help="Độ chồng lấn giữa các chunk liên tiếp (ký tự)")
    args = parser.parse_args()

    theory_chunks = build_theory_chunks(args.ocr_dir, args.max_chars, args.overlap)
    qa_chunks = build_qa_chunks(args.qa_excel)
    all_chunks = theory_chunks + qa_chunks

    args.out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out_jsonl, "w", encoding="utf-8") as f:
        for ch in all_chunks:
            f.write(json.dumps(ch, ensure_ascii=False) + "\n")

    print(f"✅ Đã xuất thành công: {args.out_jsonl}")
    print(f"   • Tổng số chunk: {len(all_chunks)} (Lý thuyết: {len(theory_chunks)} | Câu hỏi: {len(qa_chunks)})")
    by_grade_th = Counter(c["lop"] for c in theory_chunks)
    by_grade_qa = Counter(c["lop"] for c in qa_chunks)
    print("   • Phân bố theo khối lớp:")
    for lop in sorted(set(by_grade_th.keys()) | set(by_grade_qa.keys())):
        print(f"     - Lớp {lop:2d}: {by_grade_th[lop]:4d} chunk lý thuyết | {by_grade_qa[lop]:3d} chunk câu hỏi")


if __name__ == "__main__":
    main()