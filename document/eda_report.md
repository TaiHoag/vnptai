# VNPT AI Hackathon 2026 — Track 2 Task EDA Report

- **Total tasks analyzed**: 106 (`100` public + `6` examples)
- **Public templates**: 37
- **Domains**: d1: 17, d2: 17, d3: 17, d4: 16, d5: 16, d6: 17

## 1. Modality & Signal Overview (100 Public Tasks)

| File Type / Signal | Count |
|---|---:|
| PDF (.pdf) | 396 |
| Images (.png/.jpg) | 136 |
| Logs/Archives (.gz/.log/.1) | 79 |
| Text (.txt) | 74 |
| SQL seeds (seed.sql) | 50 |
| Config/JSON | 40 |
| CSV (.csv) | 33 |
| Excel (.xlsx/.xls) | 25 |
| XML (.xml) | 16 |
| Word (.docx) | 14 |
| Tasks with policy PDF | 60 |
| Tasks with addendum/override signals | 24 |
| Tasks with email reply | 19 |
| Tasks with visual stamp/handwriting check | 18 |
| State-mutating tasks | 51 |

## 2. Distribution by Operational Task Type × Difficulty

| Task Type | Easy | Medium | Hard | Public Total | Examples | Score Range (Easy / Med / Hard) |
|---|---:|---:|---:|---:|---:|---|
| `CLI-Tabular` | 4 | 5 | 4 | 13 | 1 | <= 7.33 / <= 9.27 / <= 16.34 |
| `CLI-Ops-Files` | 6 | 6 | 5 | 17 | 1 | <= 17.73 / <= 25.43 / <= 28.7 |
| `CLI-Vision-Doc` | 3 | 3 | 2 | 8 | 1 | <= 8.5 / <= 12.99 / <= 15.44 |
| `WebAPI-Single` | 10 | 10 | 10 | 30 | 3 | <= 18.04 / <= 20.11 / <= 25.2 |
| `WebAPI-Multi` | 3 | 3 | 3 | 9 | 0 | <= 22.56 / <= 24.96 / <= 31.78 |
| `GUI-Desktop` | 4 | 4 | 3 | 11 | 0 | <= 13.27 / <= 17.85 / <= 18.49 |
| `GUI-X11` | 4 | 4 | 4 | 12 | 0 | <= 6.53 / <= 11.51 / <= 14.02 |
| **Total** | **34** | **35** | **31** | **100** | **6** | |

## 3. Within-Template Difficulty Spread Highlights

Templates whose public instances span the widest complexity scores (showing why instance-level difficulty matters):

| Template | Type | N | Min Score | Max Score | Spread | Subclasses Covered |
|---|---|---:|---:|---:|---:|---|
| `d5.don-hang-b2b` | `WebAPI-Multi` | 3 | 12.66 | 29.78 | 17.12 | easy, hard |
| `d5.tra-cuu-bao-hanh` | `WebAPI-Multi` | 3 | 14.68 | 31.78 | 17.10 | easy, medium, hard |
| `d3.don-thu-muc-chung` | `CLI-Ops-Files` | 4 | 12.96 | 26.93 | 13.97 | easy, medium, hard |
| `d3.phan-tich-nhat-ky` | `CLI-Ops-Files` | 4 | 13.64 | 25.43 | 11.79 | easy, medium |
| `d3.khoi-phuc-sao-luu` | `CLI-Ops-Files` | 3 | 18.98 | 27.83 | 8.85 | medium, hard |
| `d3.sua-cau-hinh` | `CLI-Ops-Files` | 3 | 17.73 | 24.87 | 7.14 | easy, medium |
| `d3.ra-soat-du-lieu-ca-nhan` | `CLI-Ops-Files` | 3 | 21.69 | 28.70 | 7.01 | medium, hard |
| `d1.cap-nhat-gia-hang-loat` | `WebAPI-Single` | 4 | 12.38 | 18.41 | 6.03 | easy, medium |
| `d1.nhap-kho-theo-giao-hang` | `WebAPI-Single` | 5 | 15.54 | 20.88 | 5.34 | easy, medium, hard |
| `d6.cong-tac-phi` | `WebAPI-Single` | 4 | 18.04 | 22.83 | 4.79 | easy, medium, hard |
| `d6.ap-dung-ma-giam-gia` | `WebAPI-Single` | 4 | 14.02 | 17.15 | 3.13 | easy |
| `d6.hoan-tien` | `WebAPI-Single` | 5 | 14.98 | 18.09 | 3.11 | easy, medium |

## 4. Example Tasks Classification (6 Graded Tasks)

| Task ID | Type | Difficulty | Score | Drivers |
|---|---|---|---:|---|
| `d1.tra-cuu-doanh-so.s0001` | `WebAPI-Single` | `easy` | 17.45 | 10,319 seed lines, policy PDF |
| `d2.tra-nhieu-ma.s0004` | `CLI-Tabular` | `easy` | 4.81 | compact single-mode task |
| `d3.chuyen-du-lieu-cu.s0004` | `CLI-Ops-Files` | `easy` | 16.70 | 8 files, 2 PDFs, addendum/override, 2 outputs |
| `d4.tong-tien-hoa-don.s0008` | `CLI-Vision-Doc` | `easy` | 7.81 | 1 image |
| `d5.xep-lich-phong-van.s0001` | `WebAPI-Single` | `easy` | 16.43 | 5 files, 2 PDFs, 1 image, email reply, 2 outputs |
| `d6.huy-doi-don.s0002` | `WebAPI-Single` | `easy` | 14.98 | 1,459 seed lines, policy PDF, state-mutating |

## 5. Complete Public Task Breakdown by Type × Difficulty

### CLI-Tabular (13 public tasks)

#### Easy (4)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d2.tach-thanh-dong.s0101` | 6.22 | 1 | 5.8 | 0 | - | compact single-mode task |
| `d2.tach-thanh-dong.s0100` | 6.24 | 1 | 6.0 | 0 | - | compact single-mode task |
| `d2.dien-gia-tri.s0101` | 7.07 | 1 | 7.7 | 0 | - | compact single-mode task |
| `d2.dien-gia-tri.s0100` | 7.33 | 1 | 7.6 | 0 | - | compact single-mode task |

#### Medium (5)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d2.cong-theo-thang.s0101` | 7.67 | 1 | 7.1 | 0 | - | compact single-mode task |
| `d2.cong-theo-thang.s0100` | 7.72 | 1 | 7.7 | 0 | - | compact single-mode task |
| `d2.max-theo-nhom.s0101` | 8.74 | 1 | 8.3 | 0 | - | compact single-mode task |
| `d2.max-theo-nhom.s0100` | 8.75 | 1 | 8.4 | 0 | - | compact single-mode task |
| `d2.bang-cong-luong.s0101` | 9.27 | 2 | 71.6 | 0 | - | policy PDF |

#### Hard (4)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d2.bang-cong-luong.s0100` | 9.29 | 2 | 73.7 | 0 | - | policy PDF |
| `d2.duyet-thanh-toan-ncc.s0100` | 16.24 | 15 | 57.3 | 0 | - | 15 files, policy PDF, addendum/override, email reply |
| `d2.duyet-thanh-toan-ncc.s0102` | 16.24 | 15 | 57.3 | 0 | - | 15 files, policy PDF, addendum/override, email reply |
| `d2.duyet-thanh-toan-ncc.s0101` | 16.34 | 16 | 57.6 | 0 | - | 16 files, policy PDF, addendum/override, email reply |

### CLI-Ops-Files (17 public tasks)

#### Easy (6)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d3.don-thu-muc-chung.s0103` | 12.96 | 7 | 53.7 | 0 | - | 7 files, policy PDF, addendum/override, 2 outputs |
| `d3.don-thu-muc-chung.s0114` | 12.96 | 7 | 53.7 | 0 | - | 7 files, policy PDF, addendum/override, 2 outputs |
| `d3.phan-tich-nhat-ky.s0110` | 13.64 | 4 | 93.1 | 0 | - | policy PDF, 1 image, 2 logs/gz, addendum/override |
| `d3.phan-tich-nhat-ky.s0106` | 13.65 | 4 | 93.2 | 0 | - | policy PDF, 1 image, 2 logs/gz, addendum/override |
| `d3.phan-tich-nhat-ky.s0102` | 16.64 | 14 | 176.1 | 0 | - | 14 files, 2 PDFs, 2 image, 10 logs/gz, addendum/override |
| `d3.sua-cau-hinh.s0100` | 17.73 | 11 | 180.1 | 0 | - | 11 files, 3 PDFs, 1 image, addendum/override, 2 outputs |

#### Medium (6)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d3.sua-cau-hinh.s0102` | 17.73 | 11 | 180.1 | 0 | - | 11 files, 3 PDFs, 1 image, addendum/override, 2 outputs |
| `d3.khoi-phuc-sao-luu.s0101` | 18.98 | 17 | 148.6 | 0 | - | 17 files, 2 PDFs, 1 image, 12 logs/gz, addendum/override, 2 outputs |
| `d3.ra-soat-du-lieu-ca-nhan.s0105` | 21.69 | 15 | 206.3 | 0 | - | 15 files, 4 PDFs, 1 image, stamp/handwriting check, 3 outputs |
| `d3.sua-cau-hinh.s0101` | 24.87 | 46 | 1792.9 | 0 | - | 46 files, 29 PDFs, 3 images, addendum/override, 2 outputs |
| `d3.don-thu-muc-chung.s0102` | 25.34 | 30 | 588.2 | 0 | - | 30 files, 12 PDFs, 6 images, addendum/override, 2 outputs |
| `d3.phan-tich-nhat-ky.s0100` | 25.43 | 52 | 1080.5 | 0 | - | 52 files, 20 PDFs, 12 images, 20 logs/gz, addendum/override |

#### Hard (5)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d3.don-thu-muc-chung.s0100` | 26.93 | 36 | 1057.1 | 0 | - | 36 files, 17 PDFs, 8 images, addendum/override, 2 outputs |
| `d3.khoi-phuc-sao-luu.s0100` | 27.73 | 43 | 1049.0 | 0 | - | 43 files, 16 PDFs, 9 images, 16 logs/gz, addendum/override, 2 outputs |
| `d3.khoi-phuc-sao-luu.s0105` | 27.83 | 45 | 1094.9 | 0 | - | 45 files, 17 PDFs, 9 images, 17 logs/gz, addendum/override, 2 outputs |
| `d3.ra-soat-du-lieu-ca-nhan.s0106` | 28.31 | 42 | 1996.8 | 0 | - | 42 files, 24 PDFs, 4 images, stamp/handwriting check, 3 outputs |
| `d3.ra-soat-du-lieu-ca-nhan.s0100` | 28.70 | 50 | 2384.7 | 0 | - | 50 files, 29 PDFs, 4 images, stamp/handwriting check, 3 outputs |

### CLI-Vision-Doc (8 public tasks)

#### Easy (3)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d4.tra-danh-sach.s0102` | 6.36 | 1 | 72.9 | 0 | - | compact single-mode task |
| `d4.trich-cong-van.s0101` | 8.47 | 1 | 1126.6 | 0 | - | compact single-mode task |
| `d4.trich-cong-van.s0100` | 8.50 | 1 | 1126.3 | 0 | - | compact single-mode task |

#### Medium (3)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d4.hoa-don-viet-tay.s0100` | 11.84 | 2 | 1488.0 | 0 | - | 2 image, stamp/handwriting check |
| `d4.hoa-don-viet-tay.s0102` | 12.99 | 3 | 2116.0 | 0 | - | 3 images, stamp/handwriting check |
| `d4.hoa-don-viet-tay.s0104` | 12.99 | 3 | 2097.0 | 0 | - | 3 images, stamp/handwriting check |

#### Hard (2)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d4.tong-theo-cua-hang.s0104` | 14.42 | 7 | 1294.0 | 0 | - | 7 files, 7 images |
| `d4.tim-hoa-don.s0100` | 15.44 | 8 | 1402.0 | 0 | - | 8 files, 8 images |

### WebAPI-Single (30 public tasks)

#### Easy (10)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d1.cap-nhat-gia-hang-loat.s0100` | 12.38 | 2 | 42.2 | 84 | - | policy PDF, state-mutating |
| `d1.cap-nhat-gia-hang-loat.s0103` | 12.39 | 2 | 42.6 | 84 | - | policy PDF, state-mutating |
| `d6.ap-dung-ma-giam-gia.s0107` | 14.02 | 2 | 158.8 | 1518 | - | 1,518 seed lines, state-mutating |
| `d1.cap-nhat-gia-hang-loat.s0117` | 14.92 | 3 | 159.7 | 449 | - | 2 PDFs, state-mutating |
| `d6.hoan-tien.s0115` | 14.98 | 2 | 140.8 | 1393 | - | 1,393 seed lines, policy PDF, state-mutating |
| `d1.nhap-kho-theo-giao-hang.s0111` | 15.54 | 4 | 195.9 | 1604 | - | 1,604 seed lines, 3 PDFs, state-mutating |
| `d6.ap-dung-ma-giam-gia.s0103` | 17.12 | 2 | 769.3 | 9509 | - | 9,509 seed lines, state-mutating |
| `d6.ap-dung-ma-giam-gia.s0104` | 17.13 | 2 | 773.2 | 9561 | - | 9,561 seed lines, state-mutating |
| `d6.ap-dung-ma-giam-gia.s0105` | 17.15 | 2 | 778.3 | 9632 | - | 9,632 seed lines, state-mutating |
| `d6.cong-tac-phi.s0101` | 18.04 | 7 | 303.1 | 703 | - | 7 files, 703 seed lines, 6 PDFs, state-mutating |

#### Medium (10)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d6.hoan-tien.s0100` | 18.06 | 2 | 707.7 | 8739 | - | 8,739 seed lines, policy PDF, state-mutating |
| `d6.cong-tac-phi.s0100` | 18.07 | 7 | 304.4 | 726 | - | 7 files, 726 seed lines, 6 PDFs, state-mutating |
| `d6.hoan-tien.s0105` | 18.07 | 2 | 708.7 | 8768 | - | 8,768 seed lines, policy PDF, state-mutating |
| `d6.hoan-tien.s0106` | 18.08 | 2 | 712.6 | 8810 | - | 8,810 seed lines, policy PDF, state-mutating |
| `d6.hoan-tien.s0101` | 18.09 | 2 | 714.8 | 8845 | - | 8,845 seed lines, policy PDF, state-mutating |
| `d1.cap-nhat-gia-hang-loat.s0101` | 18.41 | 3 | 573.6 | 2261 | - | 2,261 seed lines, policy PDF, 1 image, state-mutating |
| `d1.dieu-chinh-ton-kho.s0100` | 19.41 | 3 | 997.5 | 15372 | - | 15,372 seed lines, 2 PDFs, state-mutating |
| `d1.dieu-chinh-ton-kho.s0105` | 19.44 | 3 | 1005.2 | 15557 | - | 15,557 seed lines, 2 PDFs, state-mutating |
| `d1.nhap-kho-theo-giao-hang.s0125` | 20.10 | 5 | 778.5 | 8206 | - | 5 files, 8,206 seed lines, 3 images, state-mutating |
| `d1.nhap-kho-theo-giao-hang.s0112` | 20.11 | 5 | 775.5 | 8241 | - | 5 files, 8,241 seed lines, 3 images, state-mutating |

#### Hard (10)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d1.nhap-kho-theo-giao-hang.s0105` | 20.87 | 5 | 1032.4 | 11953 | - | 5 files, 11,953 seed lines, 3 images, state-mutating |
| `d1.nhap-kho-theo-giao-hang.s0106` | 20.88 | 5 | 1031.1 | 11964 | - | 5 files, 11,964 seed lines, 3 images, state-mutating |
| `d1.dieu-chinh-ton-kho.s0106` | 21.45 | 3 | 1566.5 | 22974 | - | 22,974 seed lines, policy PDF, 1 image, state-mutating |
| `d1.dieu-chinh-ton-kho.s0101` | 21.46 | 3 | 1594.3 | 23131 | - | 23,131 seed lines, policy PDF, 1 image, state-mutating |
| `d1.dieu-chinh-ton-kho.s0103` | 21.46 | 3 | 1571.9 | 23075 | - | 23,075 seed lines, policy PDF, 1 image, state-mutating |
| `d5.ho-so-du-thau.s0104` | 22.17 | 11 | 279.9 | 15 | - | 11 files, 9 PDFs, 1 image, addendum/override, stamp/handwriting check, email reply, 2 outputs |
| `d6.cong-tac-phi.s0103` | 22.82 | 11 | 774.8 | 4473 | - | 11 files, 4,473 seed lines, 10 PDFs, state-mutating |
| `d6.cong-tac-phi.s0102` | 22.83 | 11 | 778.1 | 4495 | - | 11 files, 4,495 seed lines, 10 PDFs, state-mutating |
| `d5.ho-so-du-thau.s0100` | 24.96 | 27 | 1330.5 | 15 | - | 27 files, 25 PDFs, 1 image, addendum/override, stamp/handwriting check, email reply, 2 outputs |
| `d5.ho-so-du-thau.s0101` | 25.20 | 30 | 1492.5 | 15 | - | 30 files, 28 PDFs, 1 image, addendum/override, stamp/handwriting check, email reply, 2 outputs |

### WebAPI-Multi (9 public tasks)

#### Easy (3)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d5.don-hang-b2b.s0104` | 12.66 | 2 | 19.4 | 44 | - | email reply, state-mutating, shop+mail |
| `d5.tra-cuu-bao-hanh.s0102` | 14.68 | 3 | 7.8 | 54 | - | email reply, state-mutating, shop+mail |
| `d5.don-hang-b2b.s0100` | 22.56 | 6 | 127.7 | 53 | - | 6 files, 2 PDFs, 1 image, addendum/override, email reply, state-mutating, shop+mail |

#### Medium (3)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d5.tra-cuu-bao-hanh.s0103` | 24.25 | 5 | 77.8 | 66 | - | 5 files, policy PDF, 1 image, addendum/override, stamp/handwriting check, email reply, state-mutating, shop+mail |
| `d5.doi-chieu-ba-ben.s0102` | 24.95 | 11 | 239.8 | 74 | - | 11 files, 5 PDFs, 4 XMLs, email reply, state-mutating, shop+mail |
| `d5.doi-chieu-ba-ben.s0100` | 24.96 | 11 | 241.3 | 74 | - | 11 files, 5 PDFs, 4 XMLs, email reply, state-mutating, shop+mail |

#### Hard (3)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d5.doi-chieu-ba-ben.s0101` | 27.84 | 19 | 465.0 | 108 | - | 19 files, 9 PDFs, 8 XMLs, email reply, state-mutating, shop+mail |
| `d5.don-hang-b2b.s0101` | 29.78 | 28 | 1151.9 | 76 | - | 28 files, 23 PDFs, 2 image, addendum/override, email reply, state-mutating, shop+mail |
| `d5.tra-cuu-bao-hanh.s0101` | 31.78 | 29 | 1995.4 | 273 | - | 29 files, 26 PDFs, addendum/override, stamp/handwriting check, email reply, state-mutating, shop+mail |

### GUI-Desktop (11 public tasks)

#### Easy (4)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d6.duyet-nghi-phep.s0102` | 11.57 | 2 | 29.1 | 85 | - | policy PDF, state-mutating |
| `d6.duyet-nghi-phep.s0100` | 11.82 | 2 | 36.8 | 98 | - | policy PDF, state-mutating |
| `d6.han-muc-cong-no.s0100` | 13.08 | 2 | 59.1 | 323 | - | policy PDF, state-mutating |
| `d6.han-muc-cong-no.s0113` | 13.27 | 2 | 65.7 | 370 | - | policy PDF, state-mutating |

#### Medium (4)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d5.chon-nha-cung-cap.s0103` | 16.63 | 4 | 110.8 | 19 | - | policy PDF, 2 image, stamp/handwriting check, email reply |
| `d1.duyet-phieu-chi-gui.s0105` | 16.70 | 4 | 117.7 | 36 | - | policy PDF, 2 image, stamp/handwriting check, state-mutating |
| `d5.cap-nhat-thong-tin-khach.s0102` | 17.37 | 4 | 97.8 | 38 | - | 3 images, stamp/handwriting check, email reply, state-mutating |
| `d1.duyet-phieu-chi-gui.s0104` | 17.85 | 5 | 164.5 | 57 | - | 5 files, policy PDF, 3 images, stamp/handwriting check, state-mutating |

#### Hard (3)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d1.duyet-phieu-chi-gui.s0116` | 18.06 | 5 | 188.4 | 77 | - | 5 files, policy PDF, 3 images, stamp/handwriting check, state-mutating |
| `d5.cap-nhat-thong-tin-khach.s0100` | 18.34 | 5 | 127.2 | 44 | - | 5 files, 4 images, stamp/handwriting check, email reply, state-mutating |
| `d5.chon-nha-cung-cap.s0101` | 18.49 | 6 | 185.2 | 27 | - | 6 files, policy PDF, 4 images, stamp/handwriting check, email reply |

### GUI-X11 (12 public tasks)

#### Easy (4)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d4.xem-hop-dong.s0101` | 5.71 | 1 | 7.4 | 0 | - | compact single-mode task |
| `d4.xem-hop-dong.s0100` | 5.81 | 1 | 7.3 | 0 | - | compact single-mode task |
| `d4.xem-bao-cao.s0101` | 6.38 | 1 | 22.3 | 0 | - | compact single-mode task |
| `d4.xem-bao-cao.s0100` | 6.53 | 1 | 27.7 | 0 | - | compact single-mode task |

#### Medium (4)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d4.doi-chieu-nhap-kho.s0100` | 6.96 | 1 | 3.2 | 0 | - | state-mutating |
| `d4.doi-chieu-nhap-kho.s0102` | 7.20 | 1 | 4.5 | 0 | - | state-mutating |
| `d2.duyet-chi-quy.s0100` | 11.51 | 2 | 34.6 | 0 | - | policy PDF, state-mutating |
| `d2.duyet-chi-quy.s0101` | 11.51 | 2 | 35.0 | 0 | - | policy PDF, state-mutating |

#### Hard (4)

| Task ID | Score | Files | KB | Seed Lines | Skins / App | Key Drivers |
|---|---:|---:|---:|---:|---|---|
| `d2.duyet-don-nghi-phep.s0100` | 11.61 | 2 | 37.5 | 0 | - | policy PDF, state-mutating |
| `d2.duyet-don-nghi-phep.s0106` | 11.63 | 2 | 38.1 | 0 | - | policy PDF, state-mutating |
| `d4.xem-tim-hoa-don.s0100` | 13.84 | 4 | 706.7 | 0 | - | 3 images |
| `d4.xem-tim-hoa-don.s0103` | 14.02 | 4 | 919.3 | 0 | - | 3 images |

