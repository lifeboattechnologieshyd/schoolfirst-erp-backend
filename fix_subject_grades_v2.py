# Move wrongly-edited curriculum subjects back to their real grade,
# together with their lessons, questions, question imports and assessments.
#
# 1. Fill FIX from the audit output (subject id -> real grade name).
# 2. Run with COMMIT = False (dry run) and check the output.
# 3. Set COMMIT = True and run again.
#
# Run on prod:
#   docker exec -i schoolfirst-erp-backend python manage.py shell < ~/fix_subject_grades_v2.py 2>/dev/null
from django.db import transaction
from django.utils import timezone
from apps.curriculum.models.curriculum import CurriculumSubject, CurriculumLesson
from apps.assessment.models.assessment import (
    Assessment, AssessmentQuestion, AssessmentQuestionImport, AssessmentAttempt,
)

# subject id -> the grade it really belongs to (the "ORIGINAL grade" from the audit)
FIX = {
    "a07ee201-6004-44d7-ad28-0b27263d6d1d": "Grade 9",   # Mathematics
    "c896d5d8-c0b2-4c99-a51b-513a23c1049a": "Grade 8",   # Mathematics
    "e97a8b0f-545c-4a31-b236-2642f58cbe27": "Grade 10",  # Mathematics
}

# lessons that really are Grade 6 content: these are NOT moved
KEEP_LESSON_IDS = []

RESTORE_DELETED = True                 # also set is_deleted = False on the subject
MOVE_ATTEMPTED_ASSESSMENTS = False     # True = also move assessments students already attempted
COMMIT = False                         # False = dry run, nothing saved

print("MODE:", "COMMIT" if COMMIT else "DRY RUN")
now = timezone.now()

for sid, grade_name in FIX.items():
    s = CurriculumSubject.objects.select_related("grade", "curriculum").get(id=sid)
    target = s.curriculum.grades.filter(name__iexact=grade_name).first()
    print("\n" + "=" * 80)
    print(f"{s.name} | {sid}")

    if not target:
        print(f"  SKIP: '{grade_name}' is not a grade of curriculum {s.curriculum.title}")
        continue

    clash = CurriculumSubject.objects.filter(
        curriculum=s.curriculum, grade=target, name__iexact=s.name, is_deleted=False,
    ).exclude(id=s.id).first()
    if clash:
        print(f"  SKIP: {target.name} already has an active '{clash.name}' ({clash.id})")
        continue

    lessons = CurriculumLesson.objects.filter(subject=s).exclude(id__in=KEEP_LESSON_IDS).exclude(grade=target)
    questions = AssessmentQuestion.all_objects.filter(subject=s).exclude(lesson_id__in=KEEP_LESSON_IDS).exclude(grade=target)
    imports = AssessmentQuestionImport.all_objects.filter(subject=s).exclude(grade=target)

    move_assessments, blocked = [], []
    for a in Assessment.all_objects.filter(subject=s).exclude(grade=target):
        attempts = AssessmentAttempt.objects.filter(assessment=a).count()
        if attempts and not MOVE_ATTEMPTED_ASSESSMENTS:
            blocked.append((a, attempts))
        else:
            move_assessments.append(a.id)

    print(f"  subject : {s.grade.name} -> {target.name}"
          + (f" | deleted {s.is_deleted} -> False" if RESTORE_DELETED and s.is_deleted else ""))
    print(f"  lessons to move     : {lessons.count()}  (kept as Grade 6: {len(KEEP_LESSON_IDS)})")
    print(f"  questions to move   : {questions.count()}")
    print(f"  imports to move     : {imports.count()}")
    print(f"  assessments to move : {len(move_assessments)}")
    for a, n in blocked:
        print(f"  NOT MOVED (students attempted {n}x): assessment '{a.title}' {a.id} [{a.grade.name}]")

    if not COMMIT:
        continue

    with transaction.atomic():
        lessons.update(grade=target, updated_at=now)
        questions.update(grade=target, updated_at=now)
        imports.update(grade=target, updated_at=now)
        Assessment.all_objects.filter(id__in=move_assessments).update(grade=target, updated_at=now)

        s.grade = target
        fields = ["grade", "updated_at"]
        if RESTORE_DELETED and s.is_deleted:
            s.is_deleted = False
            fields.append("is_deleted")
        s.save(update_fields=fields)

        s.total_lessons = CurriculumLesson.objects.filter(subject=s, is_deleted=False).count()
        s.save(update_fields=["total_lessons"])
    print("  DONE")

print("\n" + "=" * 80)
print("finished")
