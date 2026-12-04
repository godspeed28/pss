from typing import Optional

from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from ninja import NinjaAPI, Schema
from ninja.errors import HttpError

from catalog.models import Course, Enrollment, Lesson
from users.api import router as auth_router
from users.auth import jwt_auth
from users.models import User
from users.permissions import can_manage_course, require_roles

from django.test import TestCase
from django.utils import timezone
from users.security import create_access_token
from catalog.models import (
    Course, Lesson, Enrollment, Assignment, Submission
)

api = NinjaAPI(title="Simple LMS API", version="1.0")
api.add_router("/auth/", auth_router)


@api.get("/hello")
def hello(request):
    return {"message": "Selamat datang di Simple LMS API"}


# =====================================================================
# SCHEMA COURSE
# =====================================================================
class CourseOut(Schema):
    id: int
    code: str
    title: str
    is_active: bool
    lecturer_username: str


class CourseIn(Schema):
    code: str
    title: str
    lecturer_id: int
    description: str = ""


class CourseUpdate(Schema):
    code: str
    title: str
    lecturer_id: int
    description: str
    is_active: bool


class CoursePatch(Schema):
    code: Optional[str] = None
    title: Optional[str] = None
    lecturer_id: Optional[int] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None


def to_course_out(course):
    return {
        "id": course.id,
        "code": course.code,
        "title": course.title,
        "is_active": course.is_active,
        "lecturer_username": course.lecturer.username,
    }


# =====================================================================
# COURSE - GET (publik)
# =====================================================================
@api.get("/courses", response=list[CourseOut])
def list_courses(request, limit: int = 20):
    limit = max(1, min(limit, 100))
    courses = Course.objects.select_related("lecturer").order_by("code")[:limit]
    return [to_course_out(course) for course in courses]


@api.get("/courses/{course_id}", response=CourseOut)
def detail_course(request, course_id: int):
    course = get_object_or_404(
        Course.objects.select_related("lecturer"), pk=course_id
    )
    return to_course_out(course)


@api.get("/courses/{course_id}/lessons")
def course_lessons(request, course_id: int):
    course = get_object_or_404(
        Course.objects.prefetch_related("lessons"), pk=course_id
    )
    return {
        "course_code": course.code,
        "lessons": [
            {"id": lesson.id, "title": lesson.title, "order": lesson.order}
            for lesson in course.lessons.all()
        ],
    }


# =====================================================================
# POST /courses - hanya ADMIN dan LECTURER
# =====================================================================
@api.post("/courses", auth=jwt_auth, response={201: CourseOut})
def create_course(request, payload: CourseIn):
    require_roles(request.auth, "ADMIN", "LECTURER")

    if request.auth.role == "LECTURER":
        if payload.lecturer_id != request.auth.pk:
            raise HttpError(403, "Tidak boleh membuat Course untuk dosen lain")

    if not payload.code.strip() or not payload.title.strip():
        raise HttpError(400, "Kode dan judul wajib diisi")

    lecturer = User.objects.filter(
        id=payload.lecturer_id,
        role="LECTURER",
    ).first()
    if lecturer is None:
        raise HttpError(400, "Lecturer tidak ditemukan")

    try:
        with transaction.atomic():
            course = Course.objects.create(
                code=payload.code.strip(),
                title=payload.title.strip(),
                description=payload.description,
                lecturer=lecturer,
            )
    except IntegrityError:
        raise HttpError(400, "Kode Course sudah digunakan")

    return 201, to_course_out(course)


# =====================================================================
# PUT, PATCH, DELETE /courses/{course_id} - RBAC + Ownership
# =====================================================================
@api.put("/courses/{course_id}", auth=jwt_auth, response=CourseOut)
def update_course(request, course_id: int, payload: CourseUpdate):
    course = get_object_or_404(Course, pk=course_id)

    if not can_manage_course(request.auth, course):
        raise HttpError(403, "Forbidden")

    if not payload.code.strip() or not payload.title.strip():
        raise HttpError(400, "Kode dan judul wajib diisi")

    if request.auth.role == "LECTURER":
        if payload.lecturer_id != request.auth.pk:
            raise HttpError(403, "Tidak boleh mengganti pemilik Course")

    lecturer = User.objects.filter(
        id=payload.lecturer_id,
        role="LECTURER",
    ).first()
    if lecturer is None:
        raise HttpError(400, "Lecturer tidak ditemukan")

    course.code = payload.code.strip()
    course.title = payload.title.strip()
    course.description = payload.description
    course.lecturer = lecturer
    course.is_active = payload.is_active

    try:
        with transaction.atomic():
            course.save()
    except IntegrityError:
        raise HttpError(400, "Kode Course sudah digunakan")

    return to_course_out(course)


@api.patch("/courses/{course_id}", auth=jwt_auth, response=CourseOut)
def patch_course(request, course_id: int, payload: CoursePatch):
    course = get_object_or_404(Course, pk=course_id)

    if not can_manage_course(request.auth, course):
        raise HttpError(403, "Forbidden")

    data = payload.dict(exclude_unset=True)

    if not data:
        raise HttpError(400, "Tidak ada data yang diperbarui")

    if any(value is None for value in data.values()):
        raise HttpError(400, "Field tidak boleh null")

    if "code" in data:
        if not data["code"] or not data["code"].strip():
            raise HttpError(400, "Kode tidak boleh kosong")
        course.code = data["code"].strip()

    if "title" in data:
        if not data["title"] or not data["title"].strip():
            raise HttpError(400, "Judul tidak boleh kosong")
        course.title = data["title"].strip()

    if "description" in data:
        course.description = data["description"]

    if "is_active" in data:
        course.is_active = data["is_active"]

    if "lecturer_id" in data:
        if request.auth.role == "LECTURER":
            if data["lecturer_id"] != request.auth.pk:
                raise HttpError(403, "Tidak boleh mengganti pemilik Course")

        lecturer = User.objects.filter(
            id=data["lecturer_id"],
            role="LECTURER",
        ).first()
        if lecturer is None:
            raise HttpError(400, "Lecturer tidak ditemukan")
        course.lecturer = lecturer

    try:
        with transaction.atomic():
            course.save()
    except IntegrityError:
        raise HttpError(400, "Kode Course sudah digunakan")

    return to_course_out(course)


@api.delete("/courses/{course_id}", auth=jwt_auth, response={204: None})
def delete_course(request, course_id: int):
    course = get_object_or_404(Course, pk=course_id)

    if not can_manage_course(request.auth, course):
        raise HttpError(403, "Forbidden")

    course.delete()
    return 204, None


# =====================================================================
# LESSON (Modul 6 - BELUM diamankan, dibahas di Modul 8)
# =====================================================================
class LessonOut(Schema):
    id: int
    course_id: int
    course_code: str
    title: str
    order: int


class LessonIn(Schema):
    course_id: int
    title: str
    order: int


class LessonUpdate(Schema):
    course_id: int
    title: str
    order: int


class LessonPatch(Schema):
    course_id: Optional[int] = None
    title: Optional[str] = None
    order: Optional[int] = None


def to_lesson_out(lesson):
    return {
        "id": lesson.id,
        "course_id": lesson.course_id,
        "course_code": lesson.course.code,
        "title": lesson.title,
        "order": lesson.order,
    }


def check_lesson_order(course, order, exclude_id=None):
    if order < 1:
        raise HttpError(400, "Nomor urut harus lebih besar dari 0")
    qs = Lesson.objects.filter(course=course, order=order)
    if exclude_id is not None:
        qs = qs.exclude(pk=exclude_id)
    if qs.exists():
        raise HttpError(400, "Nomor urut sudah digunakan pada Course ini")


@api.get("/lessons", response=list[LessonOut])
def list_lessons(request, limit: int = 20, course_id: Optional[int] = None):
    limit = max(1, min(limit, 100))
    qs = Lesson.objects.select_related("course")
    if course_id is not None:
        qs = qs.filter(course_id=course_id)
    lessons = qs.order_by("course__code", "order")[:limit]
    return [to_lesson_out(lesson) for lesson in lessons]


@api.get("/lessons/{lesson_id}", response=LessonOut)
def detail_lesson(request, lesson_id: int):
    lesson = get_object_or_404(
        Lesson.objects.select_related("course"), pk=lesson_id
    )
    return to_lesson_out(lesson)


@api.post("/lessons", response={201: LessonOut})
def create_lesson(request, payload: LessonIn):
    if not payload.title.strip():
        raise HttpError(400, "Judul wajib diisi")

    course = Course.objects.filter(pk=payload.course_id).first()
    if course is None:
        raise HttpError(400, "Course tidak ditemukan")

    check_lesson_order(course, payload.order)

    try:
        with transaction.atomic():
            lesson = Lesson.objects.create(
                course=course,
                title=payload.title.strip(),
                order=payload.order,
            )
    except IntegrityError:
        raise HttpError(400, "Nomor urut sudah digunakan pada Course ini")

    return 201, to_lesson_out(lesson)


@api.put("/lessons/{lesson_id}", response=LessonOut)
def update_lesson(request, lesson_id: int, payload: LessonUpdate):
    lesson = get_object_or_404(Lesson, pk=lesson_id)

    if not payload.title.strip():
        raise HttpError(400, "Judul wajib diisi")

    course = Course.objects.filter(pk=payload.course_id).first()
    if course is None:
        raise HttpError(400, "Course tidak ditemukan")

    check_lesson_order(course, payload.order, exclude_id=lesson.id)

    lesson.course = course
    lesson.title = payload.title.strip()
    lesson.order = payload.order

    try:
        with transaction.atomic():
            lesson.save()
    except IntegrityError:
        raise HttpError(400, "Nomor urut sudah digunakan pada Course ini")

    return to_lesson_out(lesson)


@api.patch("/lessons/{lesson_id}", response=LessonOut)
def patch_lesson(request, lesson_id: int, payload: LessonPatch):
    lesson = get_object_or_404(
        Lesson.objects.select_related("course"), pk=lesson_id
    )
    data = payload.dict(exclude_unset=True)

    if not data:
        raise HttpError(400, "Tidak ada data yang diperbarui")

    course = lesson.course
    if "course_id" in data:
        course = Course.objects.filter(pk=data["course_id"]).first()
        if course is None:
            raise HttpError(400, "Course tidak ditemukan")

    title = lesson.title
    if "title" in data:
        if not data["title"] or not data["title"].strip():
            raise HttpError(400, "Judul tidak boleh kosong")
        title = data["title"].strip()

    order = lesson.order
    if "order" in data:
        if data["order"] is None:
            raise HttpError(400, "Nomor urut tidak boleh kosong")
        order = data["order"]

    if "course_id" in data or "order" in data:
        check_lesson_order(course, order, exclude_id=lesson.id)

    lesson.course = course
    lesson.title = title
    lesson.order = order

    try:
        with transaction.atomic():
            lesson.save()
    except IntegrityError:
        raise HttpError(400, "Nomor urut sudah digunakan pada Course ini")

    return to_lesson_out(lesson)


@api.delete("/lessons/{lesson_id}", response={204: None})
def delete_lesson(request, lesson_id: int):
    lesson = get_object_or_404(Lesson, pk=lesson_id)
    lesson.delete()
    return 204, None


# =====================================================================
# ENROLLMENT (Modul 6 - BELUM diamankan, dibahas di Modul 8)
# =====================================================================
class EnrollmentOut(Schema):
    id: int
    student_id: int
    student_username: str
    course_id: int
    course_code: str
    course_title: str


class EnrollmentIn(Schema):
    student_id: int
    course_id: int


def to_enrollment_out(enrollment):
    return {
        "id": enrollment.id,
        "student_id": enrollment.student_id,
        "student_username": enrollment.student.username,
        "course_id": enrollment.course_id,
        "course_code": enrollment.course.code,
        "course_title": enrollment.course.title,
    }


@api.get("/enrollments", response=list[EnrollmentOut])
def list_enrollments(request, limit: int = 20):
    limit = max(1, min(limit, 100))
    enrollments = (
        Enrollment.objects.select_related("student", "course")
        .order_by("id")[:limit]
    )
    return [to_enrollment_out(e) for e in enrollments]


@api.post("/enrollments", response={201: EnrollmentOut})
def create_enrollment(request, payload: EnrollmentIn):
    student = User.objects.filter(
        id=payload.student_id, role="STUDENT"
    ).first()
    if student is None:
        raise HttpError(400, "Mahasiswa (STUDENT) tidak ditemukan")

    course = Course.objects.filter(pk=payload.course_id).first()
    if course is None:
        raise HttpError(400, "Course tidak ditemukan")

    if Enrollment.objects.filter(student=student, course=course).exists():
        raise HttpError(400, "Mahasiswa sudah terdaftar pada Course ini")

    try:
        with transaction.atomic():
            enrollment = Enrollment.objects.create(
                student=student, course=course
            )
    except IntegrityError:
        raise HttpError(400, "Mahasiswa sudah terdaftar pada Course ini")

    return 201, to_enrollment_out(enrollment)


@api.delete("/enrollments/{enrollment_id}", response={204: None})
def delete_enrollment(request, enrollment_id: int):
    enrollment = get_object_or_404(Enrollment, pk=enrollment_id)
    enrollment.delete()
    return 204, None

class Modul8SecurityTest(TestCase):
    def setUp(self):
        def user(name, role):
            return User.objects.create_user(
                username=name, password="TestPass123!", role=role
            )

        self.a = user("dosen_a", "LECTURER")
        self.b = user("dosen_b", "LECTURER")
        self.s1 = user("student_a", "STUDENT")
        self.s2 = user("student_b", "STUDENT")
        self.course = Course.objects.create(
            code="M8", title="Modul 8", lecturer=self.a
        )
        Enrollment.objects.create(student=self.s1, course=self.course)
        self.lesson = Lesson.objects.create(
            course=self.course, title="Lesson", content="Materi", order=1
        )
        self.task = Assignment.objects.create(
            course=self.course, title="Tugas", deadline=timezone.now()
        )
        self.sub = Submission.objects.create(
            assignment=self.task, student=self.s1, content="Jawaban"
        )

    def auth(self, user):
        return {"HTTP_AUTHORIZATION": "Bearer " + create_access_token(user)}

    def test_enroll_other(self):
        r = self.client.post("/api/enrollments", data={
            "student_id": self.s2.pk, "course_id": self.course.pk
        }, content_type="application/json", **self.auth(self.s1))
        self.assertEqual(r.status_code, 403)

    def test_lesson_nonmember(self):
        r = self.client.get(f"/api/lessons/{self.lesson.pk}",
                            **self.auth(self.s2))
        self.assertEqual(r.status_code, 403)

    def test_assignment_other_lecturer(self):
        r = self.client.patch(f"/api/assignments/{self.task.pk}",
                              data={"title": "Baru"},
                              content_type="application/json",
                              **self.auth(self.b))
        self.assertEqual(r.status_code, 403)

    def test_student_cannot_grade(self):
        r = self.client.patch(f"/api/submissions/{self.sub.pk}",
                              data={"grade": 90},
                              content_type="application/json",
                              **self.auth(self.s1))
        self.assertEqual(r.status_code, 403)
        self.sub.refresh_from_db()
        self.assertIsNone(self.sub.grade)