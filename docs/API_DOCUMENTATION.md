# API Documentation

Base service: FastAPI local service, default `http://127.0.0.1:8787`.

## Public receipt/admission pages

- `GET /health`
- `GET /receipts/{token}`
- `GET /receipts/{token}/image.png`
- `GET /receipts/{token}/download.pdf`
- `GET /admissions/{token}`

## Authenticated API

Requires `Authorization: Bearer <token>`.

- `POST /api/auth/login`
- `GET /api/auth/me`
- `POST /api/auth/change-password`
- `POST /api/auth/logout`
- `GET /api/dashboard`
- `GET /api/students`, `POST /api/students`, `GET /api/students/{id}`, `PATCH /api/students/{id}`, `DELETE /api/students/{id}` (archive)
- `GET /api/courses`
- `GET /api/enrollments`, `POST /api/enrollments`
- `GET /api/payments`, `POST /api/payments`, `POST /api/payments/{id}/reverse`
- `GET /api/events`
- `GET /api/records?table=...`

Payment creation accepts `idempotency_key`; duplicates return the existing payment.
