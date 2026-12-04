from datetime import datetime, timedelta, timezone

import jwt
from django.conf import settings
from django.test import TestCase

from catalog.models import Course, Enrollment, Lesson
from users.models import User
from users.security import create_access_token


def bearer(user):
    return f"Bearer {create_access_token(user)}"


def make_users():
    return {
        "admin": User.objects.create_user(
            username="t_admin", password="test12345", role="ADMIN"
        ),
        "lecturer_a": User.objects.create_user(
            username="t_lecturer_a", password="test12345", role="LECTURER"
        ),
        "lecturer_b": User.objects.create_user(
            username="t_lecturer_b", password="test12345", role="LECTURER"
        ),
        "student": User.objects.create_user(
            username="t_student", password="test12345", role="STUDENT"
        ),
    }


# =====================================================================
# AUTHENTICATION (M7-01 s.d. M7-06)
# =====================================================================
class AuthAPITest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="auth_user", password="test12345", role="STUDENT"
        )

    def _login(self, username, password):
        return self.client.post(
            "/api/auth/login",
            data={"username": username, "password": password},
            content_type="application/json",
        )

    def test_login_success(self):
        response = self._login("auth_user", "test12345")
        self.assertEqual(response.status_code, 200)
        self.assertIn("access_token", response.json())

    def test_login_wrong_password(self):
        response = self._login("auth_user", "salah")
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("access_token", response.json())

    def test_me_valid_token(self):
        response = self.client.get(
            "/api/auth/me", HTTP_AUTHORIZATION=bearer(self.user)
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["id"], self.user.id)
        self.assertEqual(body["username"], "auth_user")
        self.assertEqual(body["role"], "STUDENT")

    def test_me_without_token(self):
        response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 401)

    def test_me_tampered_token(self):
        fake = jwt.encode(
            {"sub": str(self.user.pk)}, "secret-palsu-yang-salah-123456789",
            algorithm="HS256",
        )
        response = self.client.get(
            "/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {fake}"
        )
        self.assertEqual(response.status_code, 401)

    def test_me_expired_token(self):
        now = datetime.now(timezone.utc)
        expired = jwt.encode(
            {
                "sub": str(self.user.pk),
                "iat": now - timedelta(hours=2),
                "exp": now - timedelta(hours=1),
            },
            settings.JWT_SECRET,
            algorithm="HS256",
        )
        response = self.client.get(
            "/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {expired}"
        )
        self.assertEqual(response.status_code, 401)


# =====================================================================
# COURSE: RBAC + OWNERSHIP
# =====================================================================
class CourseAPITest(TestCase):
    def setUp(self):
        users = make_users()
        self.admin = users["admin"]
        self.lecturer = users["lecturer_a"]      # pemilik course
        self.lecturer_b = users["lecturer_b"]
        self.student = users["student"]

        self.course = Course.objects.create(
            code="API_TEST", title="Course API Test", lecturer=self.lecturer
        )
        self.auth_header = bearer(self.lecturer)

    # ---------- helper ----------
    def _put_payload(self, **override):
        data = {
            "code": "API_UPDATED",
            "title": "Course Diperbarui",
            "lecturer_id": self.lecturer.id,
            "description": "Update dengan PUT",
            "is_active": True,
        }
        data.update(override)
        return data

    def _post_course(self, header=None, **override):
        data = {
            "code": "API_NEW",
            "title": "Course Baru",
            "lecturer_id": self.lecturer.id,
            "description": "Dibuat lewat API",
        }
        data.update(override)
        kwargs = {"data": data, "content_type": "application/json"}
        if header:
            kwargs["HTTP_AUTHORIZATION"] = header
        return self.client.post("/api/courses", **kwargs)

    # ---------- GET (publik) ----------
    def test_list_courses(self):
        response = self.client.get("/api/courses?limit=5")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(any(r["code"] == "API_TEST" for r in response.json()))

    def test_detail_course(self):
        response = self.client.get(f"/api/courses/{self.course.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["code"], "API_TEST")

    def test_course_not_found(self):
        response = self.client.get("/api/courses/99999999")
        self.assertEqual(response.status_code, 404)

    # ---------- PUT / PATCH / DELETE oleh pemilik ----------
    def test_put_course(self):
        response = self.client.put(
            f"/api/courses/{self.course.id}",
            data=self._put_payload(),
            content_type="application/json",
            HTTP_AUTHORIZATION=self.auth_header,
        )
        self.assertEqual(response.status_code, 200)
        self.course.refresh_from_db()
        self.assertEqual(self.course.title, "Course Diperbarui")

    def test_patch_course(self):
        response = self.client.patch(
            f"/api/courses/{self.course.id}",
            data={"title": "Judul Baru"},
            content_type="application/json",
            HTTP_AUTHORIZATION=self.auth_header,
        )
        self.assertEqual(response.status_code, 200)
        self.course.refresh_from_db()
        self.assertEqual(self.course.title, "Judul Baru")
        self.assertEqual(self.course.code, "API_TEST")

    def test_delete_course(self):
        response = self.client.delete(
            f"/api/courses/{self.course.id}",
            HTTP_AUTHORIZATION=self.auth_header,
        )
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Course.objects.filter(id=self.course.id).exists())

    # ---------- Tanpa token (401) ----------
    def test_put_course_without_token(self):
        response = self.client.put(
            f"/api/courses/{self.course.id}",
            data=self._put_payload(),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_patch_course_without_token(self):
        response = self.client.patch(
            f"/api/courses/{self.course.id}",
            data={"title": "X"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_delete_course_without_token(self):
        response = self.client.delete(f"/api/courses/{self.course.id}")
        self.assertEqual(response.status_code, 401)
        self.assertTrue(Course.objects.filter(id=self.course.id).exists())

    def test_post_course_without_token(self):
        response = self._post_course()
        self.assertEqual(response.status_code, 401)

    # ---------- RBAC ----------
    def test_student_cannot_create_course(self):
        response = self._post_course(header=bearer(self.student))
        self.assertEqual(response.status_code, 403)

    def test_student_cannot_delete_course(self):
        response = self.client.delete(
            f"/api/courses/{self.course.id}",
            HTTP_AUTHORIZATION=bearer(self.student),
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Course.objects.filter(id=self.course.id).exists())

    def test_lecturer_can_create_own_course(self):
        response = self._post_course(header=bearer(self.lecturer))
        self.assertEqual(response.status_code, 201)
        self.assertTrue(Course.objects.filter(code="API_NEW").exists())

    def test_lecturer_cannot_create_course_for_other_lecturer(self):
        response = self._post_course(
            header=bearer(self.lecturer), lecturer_id=self.lecturer_b.id
        )
        self.assertEqual(response.status_code, 403)

    def test_admin_can_create_course(self):
        response = self._post_course(
            header=bearer(self.admin), lecturer_id=self.lecturer_b.id
        )
        self.assertEqual(response.status_code, 201)

    # ---------- OWNERSHIP ----------
    def test_other_lecturer_cannot_put_course(self):
        response = self.client.put(
            f"/api/courses/{self.course.id}",
            data=self._put_payload(lecturer_id=self.lecturer_b.id),
            content_type="application/json",
            HTTP_AUTHORIZATION=bearer(self.lecturer_b),
        )
        self.assertEqual(response.status_code, 403)

    def test_other_lecturer_cannot_patch_course(self):
        response = self.client.patch(
            f"/api/courses/{self.course.id}",
            data={"title": "Dibajak"},
            content_type="application/json",
            HTTP_AUTHORIZATION=bearer(self.lecturer_b),
        )
        self.assertEqual(response.status_code, 403)
        self.course.refresh_from_db()
        self.assertEqual(self.course.title, "Course API Test")

    def test_other_lecturer_cannot_delete_course(self):
        response = self.client.delete(
            f"/api/courses/{self.course.id}",
            HTTP_AUTHORIZATION=bearer(self.lecturer_b),
        )
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Course.objects.filter(id=self.course.id).exists())

    def test_lecturer_cannot_transfer_ownership_patch(self):
        response = self.client.patch(
            f"/api/courses/{self.course.id}",
            data={"lecturer_id": self.lecturer_b.id},
            content_type="application/json",
            HTTP_AUTHORIZATION=self.auth_header,
        )
        self.assertEqual(response.status_code, 403)
        self.course.refresh_from_db()
        self.assertEqual(self.course.lecturer_id, self.lecturer.id)

    def test_lecturer_cannot_transfer_ownership_put(self):
        response = self.client.put(
            f"/api/courses/{self.course.id}",
            data=self._put_payload(lecturer_id=self.lecturer_b.id),
            content_type="application/json",
            HTTP_AUTHORIZATION=self.auth_header,
        )
        self.assertEqual(response.status_code, 403)

    # ---------- ADMIN ----------
    def test_admin_can_put_course(self):
        response = self.client.put(
            f"/api/courses/{self.course.id}",
            data=self._put_payload(),
            content_type="application/json",
            HTTP_AUTHORIZATION=bearer(self.admin),
        )
        self.assertEqual(response.status_code, 200)

    def test_admin_can_patch_and_transfer_ownership(self):
        response = self.client.patch(
            f"/api/courses/{self.course.id}",
            data={"lecturer_id": self.lecturer_b.id},
            content_type="application/json",
            HTTP_AUTHORIZATION=bearer(self.admin),
        )
        self.assertEqual(response.status_code, 200)
        self.course.refresh_from_db()
        self.assertEqual(self.course.lecturer_id, self.lecturer_b.id)

    def test_admin_can_delete_lecturer_course(self):
        response = self.client.delete(
            f"/api/courses/{self.course.id}",
            HTTP_AUTHORIZATION=bearer(self.admin),
        )
        self.assertEqual(response.status_code, 204)

    # ---------- 404 dengan token berizin ----------
    def test_put_course_not_found_with_token(self):
        response = self.client.put(
            "/api/courses/99999999",
            data=self._put_payload(),
            content_type="application/json",
            HTTP_AUTHORIZATION=bearer(self.admin),
        )
        self.assertEqual(response.status_code, 404)


# =====================================================================
# LESSON (Modul 6 - belum memerlukan token)
# =====================================================================
class LessonAPITest(TestCase):
    def setUp(self):
        self.lecturer = User.objects.create_user(
            username="lesson_lecturer", password="test12345", role="LECTURER"
        )
        self.course = Course.objects.create(
            code="LSN_TEST", title="Course Lesson Test", lecturer=self.lecturer
        )
        self.lesson = Lesson.objects.create(
            course=self.course, title="Lesson Awal", order=1
        )

    def test_create_lesson_success(self):
        response = self.client.post(
            "/api/lessons",
            data={"course_id": self.course.id, "title": "Lesson Baru", "order": 2},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["title"], "Lesson Baru")

    def test_put_lesson_success(self):
        response = self.client.put(
            f"/api/lessons/{self.lesson.id}",
            data={
                "course_id": self.course.id,
                "title": "Lesson Diperbarui",
                "order": 5,
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.title, "Lesson Diperbarui")

    def test_patch_lesson_success(self):
        response = self.client.patch(
            f"/api/lessons/{self.lesson.id}",
            data={"title": "Judul Patch"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.lesson.refresh_from_db()
        self.assertEqual(self.lesson.title, "Judul Patch")

    def test_delete_lesson_success(self):
        response = self.client.delete(f"/api/lessons/{self.lesson.id}")
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Lesson.objects.filter(id=self.lesson.id).exists())

    def test_create_lesson_course_not_found(self):
        response = self.client.post(
            "/api/lessons",
            data={"course_id": 99999999, "title": "Lesson X", "order": 1},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_create_lesson_duplicate_order(self):
        response = self.client.post(
            "/api/lessons",
            data={"course_id": self.course.id, "title": "Duplikat", "order": 1},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


# =====================================================================
# ENROLLMENT (Modul 6 - belum memerlukan token)
# =====================================================================
class EnrollmentAPITest(TestCase):
    def setUp(self):
        self.lecturer = User.objects.create_user(
            username="enr_lecturer", password="test12345", role="LECTURER"
        )
        self.student = User.objects.create_user(
            username="enr_student", password="test12345", role="STUDENT"
        )
        self.course = Course.objects.create(
            code="ENR_TEST", title="Course Enrollment Test", lecturer=self.lecturer
        )

    def _enroll(self, student_id, course_id):
        return self.client.post(
            "/api/enrollments",
            data={"student_id": student_id, "course_id": course_id},
            content_type="application/json",
        )

    def test_enroll_student_success(self):
        response = self._enroll(self.student.id, self.course.id)
        self.assertEqual(response.status_code, 201)

    def test_enroll_student_twice_fails(self):
        self.assertEqual(self._enroll(self.student.id, self.course.id).status_code, 201)
        self.assertEqual(self._enroll(self.student.id, self.course.id).status_code, 400)

    def test_enroll_lecturer_fails(self):
        response = self._enroll(self.lecturer.id, self.course.id)
        self.assertEqual(response.status_code, 400)

    def test_delete_enrollment(self):
        enrollment = Enrollment.objects.create(
            student=self.student, course=self.course
        )
        response = self.client.delete(f"/api/enrollments/{enrollment.id}")
        self.assertEqual(response.status_code, 204)
