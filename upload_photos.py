import io, os, uuid, zipfile
from PIL import Image, ImageOps, UnidentifiedImageError
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from apps.school.models.school import Student

# ====== CHANGE THESE ======
SCHOOL_ID = "1ddee817-8451-4b7e-94f6-cd09977a9e55"   # Oasis Public School
ZIP_PATH = "/tmp/photos.zip"
COMMIT = False          # False = dry run (nothing saved). True = upload + save
OVERWRITE = True        # False = skip students who already have a photo
# ==========================

def key(v):
    s = str(v or "").strip().upper()
    return s[:-2] if s.endswith(".0") and s[:-2].isdigit() else s

students = {key(s.admission_number): s for s in Student.objects.filter(school_id=SCHOOL_ID)}
archive = zipfile.ZipFile(ZIP_PATH)
files = [i for i in archive.infolist()
         if not i.is_dir() and "__MACOSX" not in i.filename
         and not os.path.basename(i.filename).startswith(".")
         and os.path.splitext(i.filename)[1].lower() in (".jpg", ".jpeg", ".png", ".webp")]

updated, not_found, skipped, seen = [], [], [], set()
for info in files:
    name = os.path.basename(info.filename)
    adm = key(os.path.splitext(name)[0])
    if adm in seen:
        skipped.append((name, "duplicate")); continue
    seen.add(adm)
    st = students.get(adm)
    if not st:
        not_found.append(name); continue
    if st.photo_url and not OVERWRITE:
        skipped.append((name, "already has photo")); continue
    try:
        img = Image.open(io.BytesIO(archive.read(info))); img.load()
        img = ImageOps.exif_transpose(img)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.thumbnail((600, 600))
        out = io.BytesIO(); img.save(out, "JPEG", quality=85, optimize=True)
    except (UnidentifiedImageError, OSError):
        skipped.append((name, "not a valid image")); continue

    if COMMIT:
        path = default_storage.save(f"students/photos/{SCHOOL_ID}/{adm}_{uuid.uuid4().hex[:8]}.jpg", ContentFile(out.getvalue()))
        st.photo_url = settings.MEDIA_URL + path
        st.save(update_fields=["photo_url", "updated_at"])
    updated.append((adm, st.name))

print("MODE:", "COMMIT" if COMMIT else "DRY RUN")
print("photos in zip:", len(files), "| matched:", len(updated), "| not found:", len(not_found), "| skipped:", len(skipped))
for a, n in updated[:10]: print("  OK ", a, n)
for n in not_found: print("  NOT FOUND", n)
for n, r in skipped: print("  SKIPPED  ", n, "-", r)
if COMMIT and updated:
    print("sample url:", students[updated[0][0]].photo_url)
