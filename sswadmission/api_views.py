"""Version 1 API endpoints for SSW fee payments."""

from datetime import date

from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone

from rm_system.api import (
    api_json_errors,
    api_login_required,
    api_methods,
    api_roles_required,
    form_errors,
    parse_json_body,
)
from sswadmission.forms import FeePaymentForm
from sswadmission.models import FeePayment


FINANCE_READ_ROLES = ('operation_head', 'manager', 'staff')


def _serialize_payment(payment):
    return {
        'id': payment.id,
        'payment_id': payment.payment_id,
        'receipt_number': payment.receipt_number,
        'student': {
            'id': payment.student_id,
            'student_id': payment.student.student_id,
            'full_name': payment.student.full_name,
        },
        'amount': str(payment.amount),
        'payment_date': payment.payment_date.isoformat() if payment.payment_date else None,
        'payment_method': payment.payment_method,
        'status': payment.status,
        'transaction_id': payment.transaction_id,
        'bank_name': payment.bank_name,
        'cheque_number': payment.cheque_number,
        'cheque_date': payment.cheque_date.isoformat() if payment.cheque_date else None,
        'utr_number': payment.utr_number,
        'upi_id': payment.upi_id,
        'description': payment.description,
        'notes': payment.notes,
        'created_by': payment.created_by.username if payment.created_by else None,
        'verified_by': payment.verified_by.username if payment.verified_by else None,
        'verified_at': payment.verified_at.isoformat() if payment.verified_at else None,
        'created_at': payment.created_at.isoformat(),
        'updated_at': payment.updated_at.isoformat(),
    }


@api_json_errors
@api_login_required
@api_roles_required(*FINANCE_READ_ROLES)
@api_methods('GET', 'POST')
def payments_api(request):
    """Filter and paginate payments, or record a payment using the existing form rules."""
    if request.method == 'GET':
        payments = FeePayment.objects.select_related(
            'student', 'created_by', 'verified_by'
        ).all()
        status = request.GET.get('status', '')
        method = request.GET.get('method', '')
        search = request.GET.get('search', '').strip()
        date_from = request.GET.get('date_from', '')
        date_to = request.GET.get('date_to', '')

        valid_statuses = {value for value, _label in FeePayment.PAYMENT_STATUS_CHOICES}
        valid_methods = {value for value, _label in FeePayment.PAYMENT_METHOD_CHOICES}
        if status and status not in valid_statuses:
            return JsonResponse({'detail': 'Invalid payment status filter.'}, status=400)
        if method and method not in valid_methods:
            return JsonResponse({'detail': 'Invalid payment method filter.'}, status=400)
        try:
            if date_from:
                date.fromisoformat(date_from)
                payments = payments.filter(payment_date__date__gte=date_from)
            if date_to:
                date.fromisoformat(date_to)
                payments = payments.filter(payment_date__date__lte=date_to)
        except ValueError:
            return JsonResponse({'detail': 'date_from and date_to must use YYYY-MM-DD format.'}, status=400)

        if status:
            payments = payments.filter(status=status)
        if method:
            payments = payments.filter(payment_method=method)
        if search:
            payments = payments.filter(
                Q(payment_id__icontains=search)
                | Q(receipt_number__icontains=search)
                | Q(student__student_id__icontains=search)
                | Q(student__full_name__icontains=search)
            )

        try:
            page_number = max(1, int(request.GET.get('page', '1')))
            page_size = int(request.GET.get('page_size', '50'))
        except ValueError:
            return JsonResponse({'detail': 'page and page_size must be integers.'}, status=400)
        if page_size < 1 or page_size > 100:
            return JsonResponse({'detail': 'page_size must be between 1 and 100.'}, status=400)
        page = Paginator(payments.order_by('-payment_date'), page_size).get_page(page_number)
        return JsonResponse({
            'count': page.paginator.count,
            'page': page.number,
            'page_size': page_size,
            'pages': page.paginator.num_pages,
            'results': [_serialize_payment(payment) for payment in page.object_list],
        })

    try:
        payload = parse_json_body(request)
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=400)
    form = FeePaymentForm(payload)
    if not form.is_valid():
        return JsonResponse({'errors': form_errors(form)}, status=400)

    can_verify = (
        request.user.is_superuser
        or getattr(request.user, 'role', None) in ('operation_head', 'manager')
        or request.user.has_perm('sswadmission.change_feepayment')
    )
    with transaction.atomic():
        payment = form.save(commit=False)
        payment.created_by = request.user
        if can_verify:
            payment.status = 'completed'
            payment.verified_by = request.user
            payment.verified_at = timezone.now()
        else:
            payment.status = 'pending'
        payment.save()

    return JsonResponse(
        {'payment': _serialize_payment(payment)},
        status=201,
        headers={'Location': '/api/v1/ssw/payments/{}/'.format(payment.id)},
    )


@api_json_errors
@api_login_required
@api_roles_required(*FINANCE_READ_ROLES)
@api_methods('GET')
def payment_detail_api(request, payment_id):
    payment = get_object_or_404(
        FeePayment.objects.select_related('student', 'created_by', 'verified_by'),
        pk=payment_id,
    )
    return JsonResponse({'payment': _serialize_payment(payment)})


@api_json_errors
@api_login_required
@api_methods('POST')
def payment_verification_api(request, payment_id):
    can_verify = (
        request.user.is_superuser
        or getattr(request.user, 'role', None) in ('operation_head', 'manager')
        or request.user.has_perm('sswadmission.change_feepayment')
    )
    if not can_verify:
        return JsonResponse({'detail': 'You do not have permission to verify payments.'}, status=403)

    try:
        payload = parse_json_body(request)
    except ValueError as exc:
        return JsonResponse({'detail': str(exc)}, status=400)
    action = payload.get('action')
    if action not in ('approve', 'reject'):
        return JsonResponse({'detail': 'action must be approve or reject.'}, status=400)
    notes = payload.get('notes', '')
    if not isinstance(notes, str) or len(notes) > 2000:
        return JsonResponse({'detail': 'notes must be a string of at most 2000 characters.'}, status=400)

    with transaction.atomic():
        payment = get_object_or_404(FeePayment.objects.select_for_update(), pk=payment_id)
        if payment.status != 'pending':
            return JsonResponse({'detail': 'Only pending payments can be verified.'}, status=409)
        payment.status = 'completed' if action == 'approve' else 'failed'
        payment.verified_by = request.user
        payment.verified_at = timezone.now()
        audit_line = '{} by {}'.format('Verified' if action == 'approve' else 'Rejected', request.user.username)
        if notes.strip():
            audit_line += ': ' + notes.strip()
        payment.notes = '\n'.join(part for part in (payment.notes.strip(), audit_line) if part)
        payment.save()

    payment = FeePayment.objects.select_related('student', 'created_by', 'verified_by').get(pk=payment.pk)
    return JsonResponse({'payment': _serialize_payment(payment)})
