# READ-ONLY: find duplicate fee templates and double fee assignments. Changes nothing.
#
# Run on prod:
#   docker exec -i schoolfirst-erp-backend python manage.py shell < ~/check_fee_templates.py 2>&1 | tail -80
from collections import defaultdict
from apps.fee.models.fee import FeeTemplate, FeeTemplateItem, StudentFeeAssignment

SCHOOL_ID = "1ddee817-8451-4b7e-94f6-cd09977a9e55"


def norm(name):
    return " ".join(str(name or "").lower().split())


templates = list(
    FeeTemplate.all_objects.filter(school_id=SCHOOL_ID)
    .select_related("academic_year", "grade")
    .order_by("academic_year__name", "grade__name", "created_at")
)
active = [t for t in templates if not t.is_deleted and t.is_active]
assign_count = defaultdict(int)
for a in StudentFeeAssignment.objects.filter(fee_template__school_id=SCHOOL_ID, is_deleted=False):
    assign_count[a.fee_template_id] += 1


def show(t):
    items = FeeTemplateItem.objects.filter(fee_template=t, is_deleted=False).select_related("fee_type")
    total = sum(i.amount for i in items)
    return (f"{t.name!r} | {t.academic_year.name} | {t.grade.name} | active {t.is_active} | deleted {t.is_deleted} "
            f"| items {items.count()} total {total} | students {assign_count[t.id]} | created {t.created_at:%d-%b %H:%M} | {t.id}")


# 1. Same name (ignoring case/spaces) for the same year + grade
print("== 1. SAME NAME, same year + grade (case/space differences or deleted copies) ==")
groups = defaultdict(list)
for t in templates:
    groups[(t.academic_year_id, t.grade_id, norm(t.name))].append(t)
n1 = 0
for ts in groups.values():
    if len(ts) > 1:
        n1 += 1
        for t in ts:
            print("  ", show(t))
        print()
print("  groups:", n1)

# 2. More than one ACTIVE template for the same year + grade
print("\n== 2. GRADES WITH MORE THAN ONE ACTIVE TEMPLATE ==")
by_grade = defaultdict(list)
for t in active:
    by_grade[(t.academic_year_id, t.grade_id)].append(t)
n2 = 0
for ts in by_grade.values():
    if len(ts) > 1:
        n2 += 1
        for t in ts:
            print("  ", show(t))
        print()
print("  grades:", n2)

# 3. Same fee type inside two active templates of the same year + grade
print("\n== 3. SAME FEE TYPE IN TWO ACTIVE TEMPLATES OF ONE GRADE ==")
n3 = 0
for (ay, g), ts in by_grade.items():
    if len(ts) < 2:
        continue
    seen = defaultdict(list)
    for i in FeeTemplateItem.objects.filter(fee_template__in=ts, is_deleted=False).select_related("fee_type", "fee_template"):
        seen[i.fee_type.name].append(f"{i.fee_template.name} ({i.amount})")
    for fee_type, where in seen.items():
        if len(where) > 1:
            n3 += 1
            print(f"   {ts[0].grade.name} | {fee_type}: {where}")
print("  cases:", n3)

# 4. Students assigned to more than one template in the same year,
#    and students charged the same fee type twice
print("\n== 4. STUDENTS WITH MORE THAN ONE TEMPLATE IN A YEAR ==")
per_student = defaultdict(list)
for a in (StudentFeeAssignment.objects
          .filter(fee_template__school_id=SCHOOL_ID, is_deleted=False)
          .select_related("student", "fee_template", "fee_template__academic_year")):
    per_student[(a.student_id, a.fee_template.academic_year_id)].append(a)
n4 = n5 = 0
for (sid, ay), assigns in per_student.items():
    if len(assigns) < 2:
        continue
    n4 += 1
    st = assigns[0].student
    names = [a.fee_template.name for a in assigns]
    types = defaultdict(list)
    for i in FeeTemplateItem.objects.filter(fee_template__in=[a.fee_template for a in assigns], is_deleted=False).select_related("fee_type", "fee_template"):
        types[i.fee_type.name].append(i.fee_template.name)
    double = {k: v for k, v in types.items() if len(v) > 1}
    if double:
        n5 += 1
    if n4 <= 30:
        print(f"   {st.admission_number} {st.name} | templates {names}" + (f" | DOUBLE FEE TYPE {double}" if double else ""))
print(f"  students with >1 template: {n4} | charged same fee type twice: {n5}")
