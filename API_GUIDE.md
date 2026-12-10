# Version 1 API

The API is mounted at `/api/v1/`. It uses the site's existing Django session login. Browser clients must send the session cookie and a valid CSRF token on `POST` and `PATCH` requests. Bearer-token authentication for native mobile or third-party clients is not included yet.

Unauthenticated requests return `401`; authenticated users without the required role receive `403`. Invalid input returns `400`, missing records return JSON `404`, and attempts to repeat a completed payment verification return `409`.

## Teacher attendance and notes

| Method and route | Access | Purpose |
|---|---|---|
| `GET /teacher/classes/{classroom_id}/attendance/?month=YYYY-MM` | Teacher assigned to that class | Returns the class roster and attendance for the month. `month` defaults to the current month. |
| `POST /teacher/classes/{classroom_id}/attendance/` | Teacher assigned to that class | Bulk create, update, or clear attendance. Every student must be in the class roster. |
| `GET /teacher/students/{student_id}/notes/` | Teacher assigned the student directly or through a class | Returns that teacher's notes for the student. |
| `POST /teacher/students/{student_id}/notes/` | Same as above | Creates or updates the teacher's note for one date. Existing notes can be edited for 24 hours. |

Attendance request example:

```json
{
  "records": [
    {"student_id": 41, "date": "2026-12-10", "status": "present"},
    {"student_id": 42, "date": "2026-12-10", "status": "absent", "notes": ""},
    {"student_id": 43, "date": "2026-12-10", "status": null}
  ]
}
```

`status: null` clears an existing attendance record. Valid statuses are the choices on `AttendanceRecord` (`present`, `absent`, `late`, `excused`, `holiday`). The endpoint accepts at most 500 records per request.

Note request example:

```json
{"date": "2026-12-10", "content": "Reviewed today's lesson."}
```

## Recruitment students

| Method and route | Access | Purpose |
|---|---|---|
| `GET /recruitment/students/?stage=...&status=...&search=...&page=1&page_size=25` | Operation head, manager, staff, client | Search and filter students with pagination. Client-role responses contain a reduced set of fields. |
| `POST /recruitment/students/` | Operation head, manager, staff | Register a student using the existing `StudentForm` validation and save its education, work, and document records. |
| `GET /recruitment/students/{student_id}/` | Operation head, manager, staff, client | Get a student's record. Client responses omit contact and other sensitive fields. |
| `PATCH /recruitment/students/{student_id}/` | Operation head, manager, staff | Update approved pipeline fields such as interview details, visa details, qualification, and stage. |
| `POST /recruitment/students/{student_id}/review/` | Operation head, manager, staff | Approve or decline a student with optional review notes. |

Create requests must include an active `agent_id` and the fields required by `StudentForm`. Since that form requires a student photo, successful creation normally uses `multipart/form-data`; the API also accepts JSON but returns the normal field validation errors when required form data or files are missing. The API supplies the agent code from the selected active agent rather than trusting the submitted value.

Review request example:

```json
{"status": "approved", "review_notes": "Documents reviewed."}
```

The student collection here is `dashboard.Student`, the recruitment record. It is separate from the SSW admission student resource.

## SSW payments

| Method and route | Access | Purpose |
|---|---|---|
| `GET /ssw/payments/?status=...&method=...&search=...&date_from=YYYY-MM-DD&date_to=YYYY-MM-DD&page=1&page_size=50` | Operation head, manager, staff | Search and paginate payments. |
| `POST /ssw/payments/` | Operation head, manager, staff | Record a payment using `FeePaymentForm` validation. |
| `GET /ssw/payments/{payment_id}/` | Operation head, manager, staff | Get payment and verification details. |
| `POST /ssw/payments/{payment_id}/verification/` | Operation head, manager, or a user with the Django `change_feepayment` permission | Approve or reject a pending payment. |

Payment creation example:

```json
{
  "student": 18,
  "amount": "2500.00",
  "payment_method": "bank_transfer",
  "transaction_id": "TXN-12345",
  "description": "Course fee"
}
```

The API chooses the initial payment status. Users who can verify payments record it as completed; other staff create a pending payment for review. Verification requests use `{"action":"approve","notes":"Bank record checked."}` or `{"action":"reject","notes":"Reference could not be matched."}`. Only pending payments can be verified, and successful verification updates the student's fee totals through the existing model logic.

## Response shapes

List endpoints return `count`, `page`, `page_size`, `pages`, and `results`. Create responses use `201 Created` and include a `Location` header. Validation responses include either `detail` or a field-keyed `errors` object.
