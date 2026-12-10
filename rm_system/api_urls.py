"""Versioned REST-style API routes."""

from django.urls import path

from dashboard import api_views as dashboard_api
from sswadmission import api_views as ssw_api


urlpatterns = [
    # Teacher workflows
    path('teacher/classes/<int:classroom_id>/attendance/', dashboard_api.class_attendance_api,
         name='api_class_attendance'),
    path('teacher/students/<int:student_id>/notes/', dashboard_api.student_notes_api,
         name='api_student_notes'),

    # Recruitment workflow
    path('recruitment/students/', dashboard_api.recruitment_students_api,
         name='api_recruitment_students'),
    path('recruitment/students/<int:student_id>/', dashboard_api.recruitment_student_detail_api,
         name='api_recruitment_student_detail'),
    path('recruitment/students/<int:student_id>/review/', dashboard_api.recruitment_student_review_api,
         name='api_recruitment_student_review'),

    # SSW fee payments
    path('ssw/payments/', ssw_api.payments_api, name='api_ssw_payments'),
    path('ssw/payments/<int:payment_id>/', ssw_api.payment_detail_api,
         name='api_ssw_payment_detail'),
    path('ssw/payments/<int:payment_id>/verification/', ssw_api.payment_verification_api,
         name='api_ssw_payment_verification'),
]
