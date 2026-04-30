# English Life IELTS Platform

Flask asosidagi IELTS mock va writing platforma.

## Asosiy imkoniyatlar

- Student signup/login
- Admin panel
- Reading va Listening testlarni alohida ko'rsatish
- PDF mock upload va PDF sahifalarni PNG ko'rinishiga convert qilish
- Listening audio upload: mp3, wav, m4a, ogg, aac, webm
- Computer-delivered mock answer sheet:
  - TRUE / FALSE / NOT GIVEN
  - YES / NO / NOT GIVEN
  - A/B/C/D multiple choice
  - Matching / dropdown choices
  - Text answer / completion
  - Multi-select checkbox
- PDF sahifa ustida highlighter
- Timer, autosave, zoom, page jump, dark mode va submit
- Writing task upload, essay submission, admin feedback

## Admin test qo'shish

Admin panelga kiring:

```text
/admin
```

Default admin:

```text
admin@englishlife.local
Admin12345
```

Production uchun admin parolni kirgandan keyin darhol o'zgartiring.

## Question input schema

Admin test yuklaganda `Question input schema` maydoniga savol turlarini yozadi.

Misol:

```text
1-5=tfn
6-10=abcd
11-14=ynng
15-20=text
21-26=matching:A,B,C,D,E,F,G
27-30=select:North,South,East,West
31-32=multi:A,B,C,D,E
```

Qisqartmalar:

```text
tfn      TRUE/FALSE/NOT GIVEN
ynng     YES/NO/NOT GIVEN
abcd     A/B/C/D
text     yoziladigan javob
matching dropdown tanlov
select   dropdown tanlov
multi    checkbox orqali bir nechta tanlov
```

## Answer key

```text
1=TRUE
2=FALSE
3=NOT GIVEN
6=A
7=C
15=working environment
```

Bitta savol uchun bir nechta qabul qilinadigan javob bo'lsa `|` bilan ajrating:

```text
15=work environment|working environment
```

## Lokal ishga tushirish

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Browser:

```text
http://127.0.0.1:5000
```

## Railway

Procfile mavjud:

```text
web: gunicorn app:app
```

Muhim: SQLite va local upload papkalar Railway restart/deploy paytida yo'qolishi mumkin. Real production uchun PostgreSQL va persistent storage/cloud storage tavsiya qilinadi.

## Auto question type detection upgrade

Admin panel now has an automatic IELTS question-type detector for Reading and Listening PDFs.

How it works:

1. Upload the PDF as usual.
2. Keep **PDF ichidagi IELTS instructionlardan savol turini avtomatik aniqlash** checked.
3. The system extracts text from the PDF and looks for IELTS instruction blocks such as:
   - `Questions 1-5`
   - `TRUE / FALSE / NOT GIVEN`
   - `YES / NO / NOT GIVEN`
   - `Choose the correct letter, A, B, C or D`
   - `Choose TWO letters, A-E`
   - `Complete the notes/table/summary`
   - `Write ONE WORD ONLY`
   - `Match each...`, `Which paragraph...`, `List of headings`
4. It automatically builds the CD mock answer sheet:
   - TFNG/YNNG => radio buttons
   - single multiple choice => radio buttons
   - matching/list of headings => dropdown
   - choose two/three letters => checkboxes
   - completion/short answer => typed text input
5. Use **PDF’dan schema preview qilish** to preview the detected schema before uploading.
6. If the PDF is scanned image-only or the format is unusual, the system falls back to typed-answer inputs. You can write manual corrections in the textarea; manual corrections override auto-detection.

Manual correction examples:

```text
1-5=tfn
6-10=abcd
11-14=ynng
15-20=text
21-26=matching:A,B,C,D,E,F,G
27-30=multi:A,B,C,D,E
```

Important: fully automatic detection requires the PDF to contain selectable/extractable text. Scanned PDFs need OCR first or manual correction.
