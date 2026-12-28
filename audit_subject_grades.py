# READ-ONLY audit: subjects whose grade does not match their lessons / questions / assessments.
# Changes nothing in the database.
#
# Run on prod:
#   docker exec -i schoolfirst-erp-backend python manage.py shell < ~/audit_subject_grades.py 2>/dev/null
from collections import Counter, defaultdict
from apps.curriculum.models.curriculum import CurriculumSubject, CurriculumLesson
from apps.assessment.models.assessment import Assessment, AssessmentQuestion, AssessmentAttempt

ONLY_CURRICULUM_ID = None    # e.g. "c59a009d-f202-4e1e-b0f7-64853c2cc56b", or None for all
SHOW_ITEMS = 5               # how many wrong-grade lessons/questions to list per subject


def gname(g):
    return g.name if g else "-"


subjects = CurriculumSubject.objects.select_related("grade", "curriculum").order_by("curriculum__title", "name")
if ONLY_CURRICULUM_ID:
    subjects = subjects.filter(curriculum_id=ONLY_CURRICULUM_ID)

problems = 0
for s in subjects:
    lessons = list(CurriculumLesson.objects.filter(subject=s).select_related("grade").order_by("created_at"))
    questions = list(AssessmentQuestion.all_objects.filter(subject=s).select_related("grade").order_by("created_at"))
    assessments = list(Assessment.all_objects.filter(subject=s).select_related("grade").order_by("created_at"))

    l_grades = Counter(gname(l.grade) for l in lessons if not l.is_deleted)
    q_grades = Counter(gname(q.grade) for q in questions if not q.is_deleted)
    a_grades = Counter(gname(a.grade) for a in assessments if not a.is_deleted)

    all_grades = set(l_grades) | set(q_grades) | set(a_grades) | {gname(s.grade)}
    if len(all_grades) <= 1:
        continue

    problems += 1
    print("\n" + "=" * 90)
    print(f"{s.name} | subject id {s.id}")
    print(f"  curriculum: {s.curriculum.title} | subject grade NOW: {gname(s.grade)} | deleted: {s.is_deleted}")
    print(f"  subject created {s.created_at:%Y-%m-%d %H:%M} | last edit {s.updated_at:%Y-%m-%d %H:%M} by {getattr(s, 'updated_by_id', None)}")
    print(f"  lessons by grade:     {dict(l_grades)}")
    print(f"  questions by grade:   {dict(q_grades)}")
    print(f"  assessments by grade: {dict(a_grades)}")

    # first lesson grade = the grade the subject was built for
    first = next((l for l in lessons if not l.is_deleted), None)
    original = gname(first.grade) if first else None
    print(f"  ORIGINAL grade (from first lesson): {original}")

    wrong_l = [l for l in lessons if not l.is_deleted and gname(l.grade) != original]
    for l in wrong_l[:SHOW_ITEMS]:
        print(f"    lesson  [{gname(l.grade)}] {l.created_at:%Y-%m-%d %H:%M} by {getattr(l, 'created_by_id', None)} | {l.title}")
    if len(wrong_l) > SHOW_ITEMS:
        print(f"    ... {len(wrong_l) - SHOW_ITEMS} more lessons")

    wrong_q = [q for q in questions if not q.is_deleted and gname(q.grade) != original]
    for q in wrong_q[:SHOW_ITEMS]:
        print(f"    question[{gname(q.grade)}] {q.created_at:%Y-%m-%d %H:%M} by {getattr(q, 'created_by_id', None)} | {str(q.question)[:70]}")
    if len(wrong_q) > SHOW_ITEMS:
        print(f"    ... {len(wrong_q) - SHOW_ITEMS} more questions")

    for a in assessments:
        if not a.is_deleted and gname(a.grade) != original:
            attempts = AssessmentAttempt.objects.filter(assessment=a).count()
            print(f"    assessment[{gname(a.grade)}] {a.created_at:%Y-%m-%d %H:%M} | {a.title} | student attempts: {attempts}")

print("\n" + "=" * 90)
print("subjects with mixed grades:", problems)
