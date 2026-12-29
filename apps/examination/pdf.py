"""
Hall ticket + report card PDFs (WeasyPrint).

    from apps.examination.pdf import (
        render_hall_tickets, render_report_cards,
        save_hall_ticket_pdf, save_report_card_pdf,
        generate_pdfs_in_background,
    )

Templates: templates/pdf/hall_tickets.html (3 per A4 page)
           templates/pdf/report_cards.html (1 per A4 page)
"""
import threading
from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db import close_old_connections
from django.db.models import Max
from django.utils import timezone

from apps.attendance.models.attendance import StudentAttendance
from apps.examination.models import (
    ExaminationResult,
    ExaminationSchedule,
    GradeConfiguration,
    HallTicket,
    ReportCard,
)
from shared.utils.logger import application_logger
from shared.utils.pdf import render_pdf, save_pdf

PAPERS_PER_ROW = 6          # hall ticket: subjects per row (like the school sample)
TICKETS_PER_PAGE = 3        # hall ticket: tickets per A4 page
DEFAULT_COLOR = "#16803c"   # school name colour when school.primary_color is empty

CHART_COLORS = ("#3a3f4b", "#9aa3b2", "#5d6676")   # max marks, class high, obtained


# ======================================================================
# Small helpers
# ======================================================================

def school_header(school):
    address = ", ".join(part for part in [school.address, school.city, school.state] if part)
    if school.pincode:
        address = f"{address} - {school.pincode}" if address else school.pincode

    return {
        "name": (school.name or "").upper(),
        "board": school.board,
        "logo": school.logo or None,
        "address": address,
        "phone": school.phone_number,
        "email": school.email,
        "color": school.primary_color or DEFAULT_COLOR,
    }


def fmt_time(value):
    return value.strftime("%I:%M %p") if value else ""


def num(value):
    """Decimal -> clean number for printing: 100.00 -> 100, 72.50 -> 72.5"""
    if value is None:
        return None
    value = Decimal(str(value))
    return int(value) if value == value.to_integral() else float(value.normalize())


def chunks(items, size):
    return [items[i:i + size] for i in range(0, len(items), size)]


# ======================================================================
# HALL TICKETS
# ======================================================================

def hall_ticket_data(hall_tickets):
    hall_tickets = list(hall_tickets)

    exam_ids = {ht.examination_id for ht in hall_tickets}
    grade_ids = {ht.student.grade_id for ht in hall_tickets}

    papers_by_class = defaultdict(list)
    for schedule in (
        ExaminationSchedule.objects
        .filter(examination_id__in=exam_ids, grade_id__in=grade_ids)
        .select_related("subject")
        .order_by("exam_date", "start_time")
    ):
        papers_by_class[(schedule.examination_id, schedule.grade_id)].append({
            "date": schedule.exam_date,
            "day": schedule.exam_date.strftime("%A").upper() if schedule.exam_date else "",
            "time": f"{fmt_time(schedule.start_time)} To {fmt_time(schedule.end_time)}",
            "subject": schedule.subject.name if schedule.subject else "",
        })

    tickets = []
    for ht in hall_tickets:
        student = ht.student
        exam = ht.examination
        papers = papers_by_class.get((exam.id, student.grade_id), [])

        rows = chunks(papers, PAPERS_PER_ROW) or [[]]
        rows = [row + [None] * (PAPERS_PER_ROW - len(row)) for row in rows]   # "-" cells

        tickets.append({
            "exam_name": exam.name,
            "academic_year": exam.academic_year.name if exam.academic_year else "",
            "name": student.name,
            "father_name": student.father_name,
            "admission_number": student.admission_number,
            "grade": student.grade.name if student.grade else "",
            "section": student.section.name if student.section else "",
            "hall_ticket_number": ht.hall_ticket_number,
            "rows": rows,
            "issue_date": timezone.localtime(ht.generated_at).date() if ht.generated_at else timezone.localdate(),
        })

    return tickets


def render_hall_tickets(hall_tickets, school):
    """All given hall tickets in one PDF, 3 per A4 page (for printing a class)."""
    tickets = hall_ticket_data(hall_tickets)
    return render_pdf("pdf/hall_tickets.html", {
        "school": school_header(school),
        "pages": chunks(tickets, TICKETS_PER_PAGE),
    })


def save_hall_ticket_pdf(hall_ticket):
    """One student's hall ticket -> storage -> hall_ticket.pdf (for the parent app)."""
    exam = hall_ticket.examination
    pdf_bytes = render_hall_tickets([hall_ticket], exam.school)
    hall_ticket.pdf = save_pdf(
        pdf_bytes,
        f"exams/{exam.id}/hall_tickets",
        hall_ticket.student.admission_number or hall_ticket.student_id,
    )
    hall_ticket.save(update_fields=["pdf", "updated_at"])
    return hall_ticket.pdf


# ======================================================================
# REPORT CARDS
# ======================================================================

def grade_ranges(school, academic_year):
    ranges = []
    for config in (
        GradeConfiguration.objects
        .filter(school=school, academic_year=academic_year)
        .order_by("-min_percentage")
    ):
        low, high = Decimal(str(config.min_percentage)), Decimal(str(config.max_percentage))
        if low <= 0:
            label = f"BELOW {int(high) + 1}"
        else:
            label = f"{num(low)}-{num(high)}"
        ranges.append({"grade": config.grade, "range": label})
    return ranges


def level_for(percentage, configs):
    """Performance level (GradeConfiguration.description) for a percentage."""
    if percentage is None:
        return None
    for config in configs:
        if config.min_percentage <= percentage <= config.max_percentage:
            return config
    return None


def attendance_summary(student, academic_year, until):
    """Working days / days present per month of the academic year, up to `until`."""
    start, end = academic_year.start_date, academic_year.end_date
    if until and until < end:
        end = until

    months = []
    cursor = date(academic_year.start_date.year, academic_year.start_date.month, 1)
    for _ in range(12):
        months.append({"key": (cursor.year, cursor.month), "label": cursor.strftime("%b").upper(),
                       "working": None, "present": None})
        cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)

    by_month = {m["key"]: m for m in months}
    for row in (
        StudentAttendance.objects
        .filter(student=student, attendance_date__gte=start, attendance_date__lte=end)
        .values_list("attendance_date", "status")
    ):
        month = by_month.get((row[0].year, row[0].month))
        if month is None:
            continue
        month["working"] = (month["working"] or 0) + 1
        present = {"PRESENT": 1, "LATE": 1, "HALF_DAY": Decimal("0.5")}.get(row[1], 0)
        month["present"] = (month["present"] or 0) + present

    working = sum(m["working"] or 0 for m in months)
    present = sum(m["present"] or 0 for m in months)
    for m in months:
        m["present"] = num(m["present"]) if m["present"] is not None else None

    return {
        "months": months,
        "working": working,
        "present": num(present),
        "percentage": round(Decimal(present) * 100 / working) if working else None,
    }


def bar_chart(subjects):
    """
    SVG bar geometry: 3 bars per subject (max marks, class high, obtained) as % of max marks.
    The plot area starts at LEFT so each subject's bars sit above its column in the
    table under the chart (legend column = ~17.5% of the width).
    """
    width, left, top, plot_height = 480, 84, 8, 100
    count = max(len(subjects), 1)
    column = (width - left) / count
    bar_width = min(16, column / 4)
    gap = 1.5

    bars = []
    for index, s in enumerate(subjects):
        group = 3 * bar_width + 2 * gap
        x0 = left + index * column + (column - group) / 2
        maximum = Decimal(str(s["max_marks"] or 0))
        for k, value in enumerate((s["max_marks"], s["class_high"], s["obtained"])):
            pct = (Decimal(str(value)) * 100 / maximum) if (value is not None and maximum) else Decimal(0)
            pct = max(Decimal(0), min(pct, Decimal(100)))
            h = float(pct) * plot_height / 100
            bars.append({
                "x": round(x0 + k * (bar_width + gap), 2),
                "y": round(top + plot_height - h, 2),
                "h": round(h, 2),
                "color": CHART_COLORS[k],
            })

    grid = [{"pos": top + plot_height - v, "label": v} for v in range(0, 101, 20)]
    return {"bars": bars, "bar_width": round(bar_width, 2), "width": width,
            "left": left, "label_x": left - 6, "grid": grid}


def report_card_data(report_cards):
    report_cards = list(report_cards)
    if not report_cards:
        return []

    exam_ids = {rc.examination_id for rc in report_cards}
    grade_ids = {rc.student.grade_id for rc in report_cards}
    student_ids = {rc.student_id for rc in report_cards}

    schedules_by_class = defaultdict(list)
    schedule_ids = []
    for schedule in (
        ExaminationSchedule.objects
        .filter(examination_id__in=exam_ids, grade_id__in=grade_ids)
        .select_related("subject")
        .order_by("exam_date", "start_time")
    ):
        schedules_by_class[(schedule.examination_id, schedule.grade_id)].append(schedule)
        schedule_ids.append(schedule.id)

    results = {
        (r.student_id, r.examination_schedule_id): r
        for r in (
            ExaminationResult.objects
            .filter(examination_schedule_id__in=schedule_ids, student_id__in=student_ids)
            .select_related("grade_configuration")
        )
    }

    # highest marks per paper (whole grade) -> "SUB. HIGH SCORE"
    class_high = dict(
        ExaminationResult.objects
        .filter(examination_schedule_id__in=schedule_ids)
        .values("examination_schedule_id")
        .annotate(high=Max("marks_obtained"))
        .values_list("examination_schedule_id", "high")
    )

    configs_cache, ranges_cache = {}, {}
    cards = []

    for rc in report_cards:
        student, exam = rc.student, rc.examination
        year = exam.academic_year
        key = (exam.school_id, year.id)
        if key not in configs_cache:
            configs_cache[key] = list(GradeConfiguration.objects.filter(school_id=exam.school_id, academic_year=year))
            ranges_cache[key] = grade_ranges(exam.school, year)
        configs = configs_cache[key]

        subjects = []
        for schedule in schedules_by_class.get((exam.id, student.grade_id), []):
            result = results.get((student.id, schedule.id))
            obtained = result.marks_obtained if result else None
            percentage = (
                Decimal(str(obtained)) * 100 / Decimal(str(schedule.maximum_marks))
                if obtained is not None and schedule.maximum_marks else None
            )
            config = (result.grade_configuration if result and result.grade_configuration
                      else level_for(percentage, configs))
            name = schedule.subject.name if schedule.subject else ""
            subjects.append({
                "name": name.upper(),
                "short": name.upper(),
                "max_marks": num(schedule.maximum_marks),
                "obtained": num(obtained) if obtained is not None else "AB",
                "grade": (result.grade if result and result.grade else (config.grade if config else None)),
                "grade_point": num(result.grade_point if result and result.grade_point is not None
                                   else (config.grade_point if config else None)),
                "level": (config.description.upper() if config and config.description else None),
                "class_high": num(class_high.get(schedule.id)),
            })

        overall = rc.grade_configuration or level_for(rc.percentage, configs)

        chart_subjects = [
            {**s, "obtained": s["obtained"] if s["obtained"] != "AB" else None} for s in subjects
        ]

        cards.append({
            "exam_name": exam.name,
            "academic_year": year.name,
            "name": student.name,
            "father_name": student.father_name,
            "mother_name": student.mother_name,
            "admission_number": student.admission_number,
            "grade": student.grade.name if student.grade else "",
            "section": student.section.name if student.section else "",
            "subjects": subjects,
            "total": {
                "max_marks": num(rc.total_marks),
                "obtained": num(rc.obtained_marks),
                "grade": rc.grade or (overall.grade if overall else None),
                "grade_point": num(rc.grade_point if rc.grade_point is not None
                                   else (overall.grade_point if overall else None)),
                "level": overall.description.upper() if overall and overall.description else None,
            },
            "grade_ranges": ranges_cache[key],
            "attendance": attendance_summary(student, year, exam.end_date),
            "teacher_remarks": rc.teacher_remarks,
            "chart": bar_chart(chart_subjects),
        })

    return cards


def render_report_cards(report_cards, school):
    """All given report cards in one PDF, one per A4 page."""
    return render_pdf("pdf/report_cards.html", {
        "school": school_header(school),
        "cards": report_card_data(report_cards),
    })


def save_report_card_pdf(report_card):
    """One student's report card -> storage -> report_card.pdf (for the parent app)."""
    exam = report_card.examination
    pdf_bytes = render_report_cards([report_card], exam.school)
    report_card.pdf = save_pdf(
        pdf_bytes,
        f"exams/{exam.id}/report_cards",
        report_card.student.admission_number or report_card.student_id,
    )
    report_card.save(update_fields=["pdf", "updated_at"])
    return report_card.pdf


# ======================================================================
# Background generation (after bulk generate APIs)
# ======================================================================

def _generate(kind, ids):
    close_old_connections()
    done = failed = 0
    try:
        if kind == "hall_ticket":
            items = (HallTicket.objects.filter(id__in=ids)
                     .select_related("examination__school", "examination__academic_year",
                                     "student__grade", "student__section"))
            save = save_hall_ticket_pdf
        else:
            items = (ReportCard.objects.filter(id__in=ids)
                     .select_related("examination__school", "examination__academic_year",
                                     "student__grade", "student__section", "grade_configuration"))
            save = save_report_card_pdf

        for item in items:
            try:
                save(item)
                done += 1
            except Exception:
                failed += 1
                application_logger.exception(f"{kind}_pdf_failed", id=str(item.id))
    finally:
        application_logger.info(f"{kind}_pdfs_generated", done=done, failed=failed)
        close_old_connections()


def generate_pdfs_in_background(kind, ids):
    """kind: "hall_ticket" or "report_card". Call inside transaction.on_commit."""
    ids = [str(i) for i in ids]
    if ids:
        threading.Thread(target=_generate, args=(kind, ids), daemon=True).start()
