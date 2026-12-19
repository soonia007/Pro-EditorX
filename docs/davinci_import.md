# เอาตอนที่ตัดแล้วเข้า DaVinci Resolve (ฟรี)

`proeditorx export <ep>` (หรือปุ่ม Export ใน UI) สร้างไฟล์ใน `output/`:

| ไฟล์ | ใช้ทำอะไร |
|---|---|
| `<ep>.fcpxml` | ไทม์ไลน์ (FCPXML 1.10) ชื่อโปรเจกต์ `<ep>_cut` ลิงก์ไปที่ไฟล์วิดีโอต้นฉบับใน `inbox/<ep>/` โดยตรง ไม่มีการ render ใหม่ |
| `<ep>_fcpxml1.9.fcpxml` | ไทม์ไลน์เดียวกันแต่เป็น FCPXML 1.9 ใช้เฉพาะเมื่อ DaVinci ไม่ยอมเปิดไฟล์หลัก |
| `<ep>.srt` | ซับไทย จัดเวลาใหม่ตามไทม์ไลน์ที่ตัดแล้ว บรรทัดละไม่เกิน 42 ตัวอักษร |
| `<ep>_markers.edl` | marker สีที่ต้นทุกฉาก (สีตาม beat) |
| `<ep>_youtube.txt` | ชื่อตอน, ไอเดียภาพปก, chapters สำหรับ description ของ YouTube |

ก่อนเปิดใน DaVinci ตรวจไฟล์ได้ด้วย `proeditorx validate <ep>`: อ่าน .fcpxml ใหม่อีกรอบ แล้วเช็กความยาวรวม, ไม่มีช่องว่างหรือคลิปซ้อนกัน, ไม่มีคลิปเกินความยาวไฟล์ต้นฉบับ, ทุกเวลาตรงเฟรม, จำนวน track เสียงตรงกับไฟล์ และซับอยู่ในไทม์ไลน์ ขั้น export ก็ตรวจให้อัตโนมัติอยู่แล้ว

## FCPXML 1.10 หรือ 1.9

ทั้งสองเวอร์ชันมีเนื้อหาเหมือนกัน (ส่วนที่ใช้ไม่มีอะไรต่างกันระหว่าง 1.9 กับ 1.10) และผ่านการตรวจกับ DTD ทางการของ Apple ทั้งคู่ ทดสอบกับวิดีโอ 30, 29.97, 59.94 fps, 1–2 ไฟล์ และไฟล์ OBS ที่มีเสียง 3 track

- ใช้ `<ep>.fcpxml` (1.10) ก่อน
- ถ้า DaVinci ขึ้น error ตอน import ให้ใช้ `<ep>_fcpxml1.9.fcpxml` แทน และตั้งค่าใน `config.yaml` เป็น `export: {fcpxml_version: "1.9"}` เพื่อให้ไฟล์หลักเป็น 1.9 ตั้งแต่นี้ไป

**สถานะ:** ผู้ใช้ยืนยันแล้ว (2026-12-19): ไฟล์ `<ep>.fcpxml` (1.10) import เข้า DaVinci Resolve ฟรีได้ และคลิปลิงก์กับวิดีโอตามปกติ ยังไม่ต้องใช้ไฟล์ 1.9

## 1. นำไทม์ไลน์เข้า

1. เปิด DaVinci Resolve แล้วสร้าง **โปรเจกต์ใหม่ที่ยังว่าง** (หน้า Project Manager › New Project)
2. **File › Import › Timeline…** (Ctrl+Shift+I) แล้วเลือก `output/<ep>.fcpxml`
3. ในหน้าต่าง Load XML ให้ติ๊ก:
   - **Automatically set project settings**: ตั้งความละเอียดและ frame rate ของโปรเจกต์ให้ตรงกับไทม์ไลน์ ใช้ได้เฉพาะโปรเจกต์ที่ยังว่าง
   - **Automatically import source clips into media pool**
   - ช่องอื่นปล่อยตามเดิม แล้วกด **OK**
4. จะได้ไทม์ไลน์ `<ep>_cut` ชื่อคลิปแต่ละตัวเป็น `เลขฉาก beat ชื่อฉาก` เช่น `05 tension โดนตัวตี ออกซิเจนใกล้หมด`
5. ตรวจ:
   - เวลาเริ่มของไทม์ไลน์ควรเป็น **00:00:00:00**
   - คลิปจากไฟล์ OBS ควรมี track เสียงครบ (ไฟล์ที่อัดแยก 3 track จะเห็น A1–A3)

ถ้าโปรเจกต์ไม่ว่าง หรือไม่ได้ติ๊ก Automatically set project settings ให้ไปตั้งที่ **File › Project Settings › Master Settings** ก่อน import: Timeline resolution กับ Timeline frame rate ต้องตรงกับวิดีโอ (เช่น 1920x1080, 30 หรือ 29.97 หรือ 60 หรือ 59.94)

## 2. ลิงก์ไฟล์วิดีโอใหม่ (ถ้าคลิปเป็นสีแดง / Media Offline)

ไทม์ไลน์ชี้ไปที่ path เต็มของไฟล์ใน `inbox/<ep>/` ตอนที่ export ถ้าย้ายโฟลเดอร์ เปลี่ยนชื่อไฟล์ หรือเปิดบนเครื่องอื่น คลิปจะ offline

1. ในหน้า Edit ไปที่ **Media Pool** แล้วเลือกคลิปที่ offline (Ctrl+A เลือกทั้งหมดได้)
2. คลิกขวา › **Relink Selected Clips…** แล้วเลือกโฟลเดอร์ `inbox/<ep>/`
   (DaVinci 18.5 ขึ้นไปมีปุ่ม Relink Media รูปโซ่ที่ด้านบนของ Media Pool ด้วย: กดแล้วกด **Locate** แล้วเลือกโฟลเดอร์เดียวกัน)
3. ห้ามเปลี่ยนชื่อไฟล์วิดีโอใน inbox เพราะ DaVinci ใช้ชื่อไฟล์จับคู่

## 3. ซับไทย

1. **File › Import › Subtitle…** แล้วเลือก `output/<ep>.srt` ไฟล์ซับจะไปอยู่ใน Media Pool
2. คลิกขวาที่ไฟล์ซับใน Media Pool › **Insert Selected Subtitles to Timeline Using Timecode**
   หรือลากไปวางบนไทม์ไลน์ที่ 00:00:00:00 จะได้ track ซับ (ST1)
3. คำผิดที่เจอซ้ำ (เช่น ชื่อในเกม): เพิ่มใน `presets/subtitle_fixes.txt` บรรทัดละ `คำผิด => คำถูก` แล้ว Export ใหม่ (ไม่ต้องวิเคราะห์ใหม่)
   ถ้าอยากให้ข้อความไทยแม่นขึ้นมาก: รัน `proeditorx thai-model` ครั้งเดียว แล้วกด "วิเคราะห์ใหม่" (ไม่ต้องติ๊ก "ทำใหม่ทั้งหมด": ใช้ผล large-v3 เดิม ทำแค่ขั้นข้อความไทย)
4. ฟอนต์ไทย: คลิกที่หัว track ซับ แล้วไปที่ **Inspector › Track › Style › Font** เลือกฟอนต์ที่มีภาษาไทย เช่น Leelawadee UI, Tahoma หรือ Sarabun ถ้าตัวอักษรเป็นกล่องสี่เหลี่ยม แปลว่าฟอนต์ไม่มีภาษาไทย

## 4. Marker

มี marker 2 ชุด แนะนำให้ใช้ **ชุด EDL**

| | ที่มา | สี | ข้อความ |
|---|---|---|---|
| **EDL (แนะนำ)** | `<ep>_markers.edl` | ✅ สีตาม beat | ชื่อ = `เลขฉาก beat · ชื่อฉาก` |
| FCPXML | ติดมากับไทม์ไลน์เอง | ❌ สีเดียว (FCPXML ไม่มีช่องเก็บสี) | ชื่อ = `beat ชื่อฉาก`, note = เหตุผลที่เก็บฉากนี้ / วิธีตัด |

นำ marker สีเข้า:
1. ใน Media Pool คลิกขวาที่ไทม์ไลน์ `<ep>_cut` › **Timelines › Import › Timeline Markers from EDL…**
2. เลือก `output/<ep>_markers.edl`
3. marker จะขึ้นที่แถบเวลาเหนือไทม์ไลน์ ต้นทุกฉาก

สีตาม beat: hook แดง, goal น้ำเงิน, tension เหลือง, peak ม่วง, funny เขียว, ending ฟ้า, filler ครีม

marker ชุด FCPXML จะติดอยู่บนคลิปเป็นสีเดียว เก็บไว้ดู note ได้ ถ้าไม่ต้องการ คลิกขวาที่ไทม์ไลน์ › Delete Markers › All Markers ได้ แต่ให้ทำ**ก่อน** import EDL เพราะคำสั่งนี้ลบ marker สีด้วย

## 5. ถ้าเจอปัญหา

| อาการ | วิธีแก้ |
|---|---|
| import ไม่ได้ หรือขึ้น error ของ XML | ใช้ `<ep>_fcpxml1.9.fcpxml` แทน |
| marker หรือซับเลื่อนไป 1 ชั่วโมง | ไทม์ไลน์เริ่มที่ 01:00:00:00: คลิกขวาที่ไทม์ไลน์ใน Media Pool › Timelines › **Starting Timecode…** ตั้งเป็น 00:00:00:00 |
| เสียงมี track เดียว แต่ไฟล์ OBS มี 3 track | แจ้ง Claude พร้อมภาพหน้าจอ track เสียง |
| คลิปสั้นหรือยาวผิดจากที่ควร | รัน `proeditorx validate <ep>` แล้วส่งผลมาให้ดู |
| ซับเป็นกล่องสี่เหลี่ยม | เปลี่ยนฟอนต์ตามข้อ 3 |

## 6. ความมันส์ (Phase 5): ซูม, SFX, ซับเน้นคำ, เพลง, จังหวะ

เปิด/ปิดได้ทีละอย่าง: ค่าเริ่มต้นอยู่ใน `config.yaml` (`excitement:`) และปรับเฉพาะตอนได้ในหน้า **ตรวจฉาก** ของ Monitor

| อย่าง | อยู่ตรงไหนใน DaVinci | สี marker (EDL) |
|---|---|---|
| **ซูม punch-in** 110–120% ตรงเสียงพีค / เสียงกรี๊ด: ซูมเข้า 0.2 วิ ค้าง แล้วค่อยออก | keyframe ของ **Inspector › Transform › Zoom** ในคลิป และ marker `ZOOM 120%` | ชมพู (Pink) |
| **SFX** ตามปฏิกิริยา (`presets/sfx_map.yaml`: scare→boom, fail→bruh, funny→laugh) | marker `SFX: <ชื่อ>` · ถ้ามีไฟล์ใน `presets/sfx/` จะวางเสียงบน audio track เพิ่ม (ระดับ −6 dB) | เหลือง (Lemon) |
| **เพลงตามอารมณ์** ของแต่ละ chapter (calm / tense / epic / funny) | marker `MUSIC: <mood>` · ถ้าตั้ง `place_tracks: true` จะวางเพลงจาก `presets/music/<mood>/` บนอีก track (−20 dB) | ฟ้า (Sky) |
| **เช็กจังหวะ**: ช่วงที่ไม่มีเสียงพูดและไม่มีจุดพีคนานกว่า 20 วิ | marker `JUMP CUT?` ต้นช่วงนั้น (หน้าตรวจฉากก็แสดงรายการพร้อมปุ่มดู) | ชมพูเข้ม (Rose) |
| **ซับเน้นคำ** สูงสุด 2 คำต่อบรรทัดใน [วงเล็บ] | ไฟล์ `<ep>_emphasis.srt`: ใช้เป็นตัวบอกว่าคำไหนควรทำ Text+ เด่น · ซับปกติยังใช้ `<ep>.srt` | – |

คำที่เน้นมาจาก Claude ตอนเลือกฉาก (ขอให้เลือกคำสำคัญ ≤ 4 คำต่อฉาก) ถ้าฉากไหนไม่มี จะใช้คำจาก `presets/keywords_th.txt`

**ต้องเช็กกับ DaVinci จริง (ยังไม่ได้ทดสอบ):**
1. **ซูม:** เลือกคลิปที่มี marker `ZOOM` เปิด Inspector › Transform ดูว่า Zoom มี keyframe และภาพซูมจริงไหม
   - ถ้า **ซูม**: ใช้ได้ (ถ้าไม่อยากเห็น marker ซ้ำ ตั้ง `zoom: {mode: transform}`)
   - ถ้า **ไม่ซูม** (DaVinci ทิ้ง keyframe จาก FCPXML): ตั้ง `zoom: {mode: markers}` แล้วทำซูมเองตรง marker สีชมพู
   - จดผลไว้ตรงนี้
2. **SFX / เพลง:** เช็กว่ามี audio track เพิ่ม และเสียงอยู่ตรง marker

ไฟล์ทั้งสองเวอร์ชัน (1.10 / 1.9) ที่มี keyframe ซูม, audio track เพิ่ม และ marker ใหม่ ผ่านการตรวจกับ DTD ของ Apple แล้ว
