# Pro-EditorX

ตัดคลิปเกมยาว 3–4 ชั่วโมง (คุยภาษาไทย, เล่น 2 คน) ให้เหลือตอน YouTube 30–40 นาทีที่มันส์
แล้วส่งออกเป็นไทม์ไลน์ให้ DaVinci Resolve (ฟรี) เปิดได้เลย ไม่มีการ render วิดีโอใหม่

## เริ่มใช้งาน (ครั้งแรก)

**Windows** (ต้องมี Python 3.11+ และ ffmpeg สคริปต์จะช่วยติดตั้ง ffmpeg ให้)
1. ดาวน์โหลดโปรเจกต์: `git clone https://github.com/soonia007/Pro-EditorX.git`
2. ในโฟลเดอร์โปรเจกต์ เปิด PowerShell แล้วรัน:
   `powershell -ExecutionPolicy Bypass -File install.ps1`
3. ดับเบิลคลิก **ProEditorX.bat** แล้วเบราว์เซอร์จะเปิดหน้า Monitor (http://127.0.0.1:8787)

**Mac (Apple Silicon)**
1. `git clone https://github.com/soonia007/Pro-EditorX.git`
2. ในโฟลเดอร์โปรเจกต์: `bash install.sh`
3. ดับเบิลคลิก **ProEditorX.command**

สคริปต์ติดตั้งจะ: สร้าง Python ของโปรเจกต์ใน `.venv`, ติดตั้งทุกอย่าง (Windows ที่มีการ์ด NVIDIA จะลง CUDA ให้),
สร้าง `config.yaml`, เช็ก ffmpeg แล้วรัน `proeditorx doctor` ให้ดูว่าพร้อมไหม · รันซ้ำได้เพื่ออัปเดต

## ใช้งานแต่ละตอน (ทำในหน้า Monitor ทั้งหมด)
1. สร้างโฟลเดอร์ใน `inbox/` เช่น `inbox/ep02/` แล้ว copy วิดีโอจาก OBS (.mkv/.mp4) ลงไป
2. การ์ด **"พบไฟล์ใหม่"** จะขึ้นมา: เลือกเกม (ถ้ามี preset) แล้วกด **เริ่ม**
3. รอวิเคราะห์ (ดู % และเวลาที่เหลือได้) แล้ว **เลือกฉากด้วย Claude Pro**: copy ข้อความ → claude.ai → วางคำตอบ (2 ขั้น)
4. **ตรวจฉาก**: ลากสลับ, ปิดฉาก, เพิ่มช่วงที่ถูกตัด, ดูตัวอย่าง, เปิด/ปิด ซูม/SFX/เพลง
5. **Export** แล้วใน DaVinci: File › Import › Timeline… เลือก `output/<ep>.fcpxml`
   (ขั้นละเอียด: [docs/davinci_import.md](docs/davinci_import.md))

## อัปเดตโปรแกรม
`git pull` แล้วรันสคริปต์ติดตั้งอีกครั้ง (`install.ps1` หรือ `install.sh`)

## ตั้งค่าที่ใช้บ่อย
- `config.yaml`: ความยาวตอน, โมเดลถอดเสียง, Claude Pro / API, ซูม/SFX/เพลง (`excitement:`)
- `presets/games/<เกม>.yaml`: คำสำคัญ, ความหมายของ beat, ความยาว, สี marker ต่อเกม (มี subnautica2, minecraft_horror)
- `presets/subtitle_fixes.txt`: แก้คำซับที่ผิดซ้ำๆ (`คำผิด => คำถูก`)
- `presets/learnings.md`: กฎจากสถิติคนดูของตอนก่อนๆ (`proeditorx learn`) ส่งให้ Claude ตอนเลือกฉาก
- ซับไทยแม่นขึ้น: `proeditorx thai-model` (ครั้งเดียว ~3 GB)

## คำสั่ง (ถ้าใช้ command line)
```
proeditorx doctor                      # เช็กเครื่อง
proeditorx monitor                     # เปิดหน้า Monitor
proeditorx run ep01 --game subnautica2 # วิเคราะห์ → เลือกฉาก → export
proeditorx analyze | select | export | validate ep01
proeditorx thai-model                  # โมเดลไทยสำหรับข้อความซับ
```

---
English: local tool, details in [CLAUDE.md](CLAUDE.md), progress in [PROGRESS.md](PROGRESS.md),
exporters in [docs/exporters.md](docs/exporters.md). Python 3.11+, ffmpeg, faster-whisper (CUDA / Apple Silicon),
FastAPI. Tests: `pytest`.
