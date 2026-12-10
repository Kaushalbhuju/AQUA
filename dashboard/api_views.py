"""Version 1 API endpoints for teacher and recruitment workflows."""

from datetime import date, datetime

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone

from candidate_portal.models import Agent
from dashboard.forms import StudentForm
from dashboard.models import (
    AttendanceRecord,
    ClassStudent,
    Classroom,
    Student,
    StudentDailyNote,
    TeacherStudentRecord,
)
from rm_system.api import (
    api_login_required,
    api_json_errors,
    api_methods,
    api_roles_required,
    form_errors,
    parse_json_body,
)


TEACHER_ROLES = ('teacher',)
RECRUITMENT_READ_ROLES = ('operation_head', 'manager', 'staff', 'client')
RECRUITMENT_WRITE_ROLES = ('operation_head', 'manager', 'staff')
RECRUITMENT_PATCH_FIELDS = {
    'japanese_name',
    'qualification',
    'experience',
    'interview_date',
    'interview_type',
    'interviewer_name',
    'interview_score',
    'interview_feedback',
    'ceo_approval_status',
    'ceo_approval_date',
    'approved_by',
    'visa_status',
    'expected_arrival',
    'accommodation_status',
    'stage',
}


def _role_error(request, allowed_roles):
    if getattr(request.user, 'role', None) not in allowed_roles and not request.user.is_superuser:
        return JsonResponse({'detail': 'You do not have permission to perform this action.'}, status=403)
    return None


def _serialize_attendance(record):
    return {
        'id': record.id,
        'student_id': record.student_id,
        'date': record.attendance_date.isoformat(),
        'status': record.status,
        'notes': record.notes or '',
    }


@api_json_errors
@api_login_required
@api_roles_required(*TEACHER_ROLES)
@api_methods('GET', 'POST')
def class_attendance_api(request, classroom_id):
    """Read or bulk-save one teacher's class attendance."""
    classroom = get_object_or_404(Classroom, pk=classroom_id, teacher=request.user)

    if request.method == 'GET':
        month_value = request.GET.get('month', timezone.localdate().strftime('%Y-%m'))
        try:
            month = datetime.strptime(month_value, '%Y-%m').date()
        except ValueError:
            return JsonResponse({'detail': 'month must use YYYY-MM format.'}, status=400)

        roster = list(
            ClassStudent.objects.filter(classroom=classroom)
            .select_related('student')
            .order_by('student__full_name')
        )
        records = AttendanceRecord.objects.filter(
            classroom=classroom,
            attendance_date__year=month.year,
            attendance_date__month=month.month,
        ).select_related('student').order_by('attendance_date', 'student__full_name')
        return JsonResponse({
            'classroom': {'id': classroom.id, 'name': classroom.name},
            'month': month.strftime('%Y-%m'),
            'students': [
                {'id': item.student_id, 'student_id': item.student.student_id,
                 'full_name': item.student.full_name}
                for item in roster
            ],
            'records': [_serialize_attendance(record) for record in records],
        })

    try:
        payload = parse_json_body(request)
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=400)

    records = payload.get('records')
    if not isinstance(records, list) or not records:
        return JsonResponse({'detail': 'records must be a non-empty array.'}, status=400)
    if len(records) > 500:
        return JsonResponse({'detail': 'A request may contain at most 500 records.'}, status=400)

    roster_ids = set(ClassStudent.objects.filter(classroom=classroom).values_list('student_id', flat=True))
    normalized = []
    seen = set()
    errors = []
    valid_statuses = {value for value, _label in AttendanceRecord.STATUS_CHOICES}

    for index, item in enumerate(records):
        if not isinstance(item, dict):
            errors.append({'index': index, 'detail': 'Each record must be a JSON object.'})
            continue
        try:
            student_id = int(item.get('student_id'))
            record_date = date.fromisoformat(item.get('date', ''))
        except (TypeError, ValueError):
            errors.append({'index': index, 'detail': 'student_id and date (YYYY-MM-DD) are required.'})
            continue
        status = item.get('status')
        if status == '':
            status = None
        if status is not None and status not in valid_statuses:
            errors.append({'index': index, 'detail': 'status is not a valid attendance status.'})
            continue
        if student_id not in roster_ids:
            errors.append({'index': index, 'detail': 'Student is not in this classroom roster.'})
            continue
        key = (student_id, record_date)
        if key in seen:
            errors.append({'index': index, 'detail': 'Duplicate student/date record.'})
            continue
        seen.add(key)
        notes = item.get('notes', '') or ''
        if not isinstance(notes, str) or len(notes) > 2000:
            errors.append({'index': index, 'detail': 'notes must be a string of at most 2000 characters.'})
            continue
        normalized.append({
            'student_id': student_id,
            'date': record_date,
            'status': status,
            'notes': notes,
        })

    if errors:
        return JsonResponse({'detail': 'One or more records are invalid.', 'errors': errors}, status=400)

    saved_count = 0
    deleted_count = 0
    with transaction.atomic():
        for record in normalized:
            lookup = {
                'student_id': record['student_id'],
                'classroom': classroom,
                'attendance_date': record['date'],
            }
            if record['status'] is None:
                deleted_count += AttendanceRecord.objects.filter(**lookup).delete()[0]
            else:
                AttendanceRecord.objects.update_or_create(
                    **lookup,
                    defaults={
                        'status': record['status'],
                        'notes': record['notes'],
                        'marked_by': request.user,
                    },
                )
                saved_count += 1

    return JsonResponse({'saved': saved_count, 'deleted': deleted_count})


def _teacher_can_access_student(user, student_id):
    return (
        TeacherStudentRecord.objects.filter(teacher=user, student_id=student_id).exists()
        or ClassStudent.objects.filter(student_id=student_id, classroom__teacher=user).exists()
    )


def _serialize_note(note):
    return {
        'id': note.id,
        'date': note.note_date.isoformat(),
        'content': note.content,
        'teacher': note.teacher.username if note.teacher else None,
        'created_at': note.created_at.isoformat(),
        'updated_at': note.updated_at.isoformat(),
        'editable': note.is_editable,
    }


@api_json_errors
@api_login_required
@api_roles_required(*TEACHER_ROLES)
@api_methods('GET', 'POST')
def student_notes_api(request, student_id):
    """List a teacher's notes or create/update their note for a date."""
    student = get_object_or_404(Student, pk=student_id)
    if not _teacher_can_access_student(request.user, student.id):
        return JsonResponse({'detail': 'This student is not assigned to you.'}, status=403)

    if request.method == 'GET':
        notes = StudentDailyNote.objects.filter(
            student=student, teacher=request.user
        ).order_by('-note_date', '-created_at')
        return JsonResponse({
            'student': {'id': student.id, 'student_id': student.student_id,
                        'full_name': student.full_name},
            'notes': [_serialize_note(note) for note in notes],
        })

    try:
        payload = parse_json_body(request)
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=400)

    content = payload.get('content')
    if not isinstance(content, str) or not content.strip():
        return JsonResponse({'detail': 'content is required and cannot be empty.'}, status=400)
    content = content.strip()
    if len(content) > 10000:
        return JsonResponse({'detail': 'content may not exceed 10000 characters.'}, status=400)
    try:
        note_date = date.fromisoformat(payload.get('date', timezone.localdate().isoformat()))
    except (TypeError, ValueError):
        return JsonResponse({'detail': 'date must use YYYY-MM-DD format.'}, status=400)

    with transaction.atomic():
        note = StudentDailyNote.objects.select_for_update().filter(
            student=student, teacher=request.user, note_date=note_date
        ).first()
        created = note is None
        if created:
            note = StudentDailyNote.objects.create(
                student=student,
                teacher=request.user,
                note_date=note_date,
                content=content,
            )
        else:
            if not note.is_editable:
                return JsonResponse({'detail': 'This note is older than 24 hours and cannot be edited.'}, status=409)
            note.content = content
            note.save(update_fields=['content', 'updated_at'])

    return JsonResponse({'note': _serialize_note(note)}, status=201 if created else 200)


def _serialize_recruitment_student(student, limited=False):
    base = {
        'id': student.id,
        'student_id': student.student_id,
        'full_name': student.full_name,
        'status': student.status,
        'stage': student.stage,
        'qualification': student.qualification,
        'experience': student.experience,
        'interview_date': student.interview_date.isoformat() if student.interview_date else None,
        'interview_type': student.interview_type,
        'created_at': student.created_at.isoformat(),
        'updated_at': student.updated_at.isoformat(),
    }
    if limited:
        return base

    base.update({
        'japanese_name': student.japanese_name,
        'date_of_birth': student.date_of_birth.isoformat() if student.date_of_birth else None,
        'email': student.email,
        'phone': student.phone,
        'permanent_address': student.permanent_address,
        'present_address': student.present_address,
        'agent': ({'id': student.agent_id, 'name': student.agent.name,
                   'agent_code': student.agent.agent_code} if student.agent_id else None),
        'interviewer_name': student.interviewer_name,
        'interview_score': student.interview_score,
        'interview_feedback': student.interview_feedback,
        'ceo_approval_status': student.ceo_approval_status,
        'visa_status': student.visa_status,
        'expected_arrival': student.expected_arrival.isoformat() if student.expected_arrival else None,
        'accommodation_status': student.accommodation_status,
        'review_notes': student.review_notes,
        'education_history': [
            {'id': item.id, 'pass_level': item.pass_level, 'school_name': item.school_name,
             'admission_year': item.admission_year, 'admission_month': item.admission_month,
             'graduation_year': item.graduation_year, 'graduation_month': item.graduation_month,
             'enrolled_years': item.enrolled_years}
            for item in student.education_history.all()
        ],
        'work_experience': [
            {'id': item.id, 'company_name': item.company_name, 'work_type': item.work_type,
             'join_date': item.join_date.isoformat() if item.join_date else None,
             'resign_date': item.resign_date.isoformat() if item.resign_date else None,
             'working_years': item.working_years}
            for item in student.work_experience.all()
        ],
        'documents': [
            {'id': item.id, 'type': item.document_type,
             'filename': item.document_file.name.rsplit('/', 1)[-1] if item.document_file else None}
            for item in student.documents.all()
        ],
    })
    return base


def _student_form_payload(request):
    if request.content_type == 'application/json':
        return parse_json_body(request)
    if request.content_type in ('multipart/form-data', 'application/x-www-form-urlencoded') or request.POST:
        return request.POST.copy()
    raise ValueError('Use application/json or multipart/form-data.')


@api_json_errors
@api_login_required
@api_roles_required(*RECRUITMENT_READ_ROLES)
@api_methods('GET', 'POST')
def recruitment_students_api(request):
    """List recruitment students or create one through the existing registration form."""
    if request.method == 'GET':
        students = Student.objects.select_related('agent').prefetch_related(
            'education_history', 'work_experience', 'documents'
        )
        role = getattr(request.user, 'role', None)
        stage = request.GET.get('stage')
        status = request.GET.get('status')
        search = request.GET.get('search', '').strip()
        if stage:
            if stage not in dict(Student.STAGE_CHOICES):
                return JsonResponse({'detail': 'Invalid stage filter.'}, status=400)
            students = students.filter(stage=stage)
        if status:
            if status not in dict(Student.STATUS_CHOICES):
                return JsonResponse({'detail': 'Invalid status filter.'}, status=400)
            students = students.filter(status=status)
        if search:
            query = Q(student_id__icontains=search) | Q(full_name__icontains=search)
            if role != 'client':
                query |= Q(email__icontains=search) | Q(phone__icontains=search)
            students = students.filter(query)

        try:
            page_number = max(1, int(request.GET.get('page', '1')))
            page_size = int(request.GET.get('page_size', '25'))
        except ValueError:
            return JsonResponse({'detail': 'page and page_size must be integers.'}, status=400)
        if page_size < 1 or page_size > 100:
            return JsonResponse({'detail': 'page_size must be between 1 and 100.'}, status=400)
        page = Paginator(students.order_by('-created_at'), page_size).get_page(page_number)
        limited = role == 'client'
        return JsonResponse({
            'count': page.paginator.count,
            'page': page.number,
            'page_size': page_size,
            'pages': page.paginator.num_pages,
            'results': [_serialize_recruitment_student(item, limited=limited) for item in page.object_list],
        })

    denied = _role_error(request, RECRUITMENT_WRITE_ROLES)
    if denied:
        return denied
    try:
        payload = _student_form_payload(request)
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=400)

    try:
        agent_id = int(payload.get('agent_id'))
        agent = Agent.objects.get(pk=agent_id, is_active=True)
    except (TypeError, ValueError, Agent.DoesNotExist):
        return JsonResponse({'detail': 'agent_id must identify an active agent.'}, status=400)

    if hasattr(payload, 'setlist'):
        payload = payload.copy()
        payload['agent_code'] = agent.agent_code
    else:
        payload = dict(payload)
        payload['agent_code'] = agent.agent_code

    form = StudentForm(payload, request.FILES, agent=agent)
    if not form.is_valid():
        return JsonResponse({'errors': form_errors(form)}, status=400)

    try:
        with transaction.atomic():
            student = form.save(commit=False)
            student.save()
            form.save_related_data(student)
    except IntegrityError:
        return JsonResponse({'detail': 'A student with one of these unique values already exists.'}, status=409)

    return JsonResponse(
        {'student': _serialize_recruitment_student(student)},
        status=201,
        headers={'Location': '/api/v1/recruitment/students/{}/'.format(student.id)},
    )


@api_json_errors
@api_login_required
@api_roles_required(*RECRUITMENT_READ_ROLES)
@api_methods('GET', 'PATCH')
def recruitment_student_detail_api(request, student_id):
    student = get_object_or_404(
        Student.objects.select_related('agent').prefetch_related(
            'education_history', 'work_experience', 'documents'
        ),
        pk=student_id,
    )
    limited = getattr(request.user, 'role', None) == 'client'

    if request.method == 'GET':
        return JsonResponse({'student': _serialize_recruitment_student(student, limited=limited)})

    denied = _role_error(request, RECRUITMENT_WRITE_ROLES)
    if denied:
        return denied
    try:
        payload = parse_json_body(request)
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=400)
    if not payload:
        return JsonResponse({'detail': 'Provide at least one field to update.'}, status=400)

    unknown = sorted(set(payload) - RECRUITMENT_PATCH_FIELDS)
    if unknown:
        return JsonResponse({'detail': 'Some fields cannot be updated here.', 'fields': unknown}, status=400)

    errors = {}
    cleaned = {}
    for name, value in payload.items():
        try:
            field = Student._meta.get_field(name)
            cleaned[name] = field.clean(value, student)
        except ValidationError as exc:
            errors[name] = list(exc.messages)
    if errors:
        return JsonResponse({'errors': errors}, status=400)

    for name, value in cleaned.items():
        setattr(student, name, value)
    student.save()
    return JsonResponse({'student': _serialize_recruitment_student(student)})


@api_json_errors
@api_login_required
@api_roles_required(*RECRUITMENT_WRITE_ROLES)
@api_methods('POST')
def recruitment_student_review_api(request, student_id):
    try:
        payload = parse_json_body(request)
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=400)
    status = payload.get('status')
    if status not in ('approved', 'declined'):
        return JsonResponse({'detail': 'status must be approved or declined.'}, status=400)
    review_notes = payload.get('review_notes', '')
    if not isinstance(review_notes, str) or len(review_notes) > 5000:
        return JsonResponse({'detail': 'review_notes must be a string of at most 5000 characters.'}, status=400)

    with transaction.atomic():
        student = get_object_or_404(Student.objects.select_for_update(), pk=student_id)
        student.status = status
        student.approved_by = request.user.get_full_name() or request.user.username
        student.reviewed_at = timezone.now()
        student.review_notes = review_notes
        student.save(update_fields=['status', 'approved_by', 'reviewed_at', 'review_notes', 'updated_at'])
    return JsonResponse({'student': _serialize_recruitment_student(student)})
