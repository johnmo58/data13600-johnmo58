"""
models.py — Data model for AttendanceChimp.

AttendanceChimp is an electronic class attendance tool.  Instructors create
courses and lectures; each lecture is assigned a random QR code.  Students
photograph the QR code and upload the image.  The system decodes the QR code,
matches it to a lecture, and records the attendance.

Entities
--------
- InstructorProfile : extends Django User → instructor-specific data
- StudentProfile    : extends Django User → student-specific data
- Course            : a course taught by one instructor
- Enrollment        : junction table linking students to courses
- Lecture           : a single class meeting (has a QR-code identifier)
- QRCodeUpload      : a student's uploaded QR-code photograph
"""

from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone

import logging
import string
import random
import zoneinfo

from PIL import Image, ImageOps

logger = logging.getLogger(__name__)  # better than print() for debugging

CHICAGO = zoneinfo.ZoneInfo("America/Chicago")


# ---------------------------------------------------------------------------
# User profiles
# ---------------------------------------------------------------------------
class InstructorProfile(models.Model):
    """Instructor-specific data, linked one-to-one to a Django User."""
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    department = models.CharField(max_length=100, blank=True)

    def __str__(self):
        return f"Instructor: {self.user.username}"


class StudentProfile(models.Model):
    """Student-specific data, linked one-to-one to a Django User."""
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    student_id = models.CharField(max_length=10, unique=True)

    def __str__(self):
        return f"Student: {self.user.username}"


# ---------------------------------------------------------------------------
# Course
# ---------------------------------------------------------------------------
class Course(models.Model):
    """A course taught by exactly one instructor.

    The meeting schedule is stored as the days the class meets
    (e.g. "MWF" or "TR", with R = Thursday) plus a start and end time.
    The course number (e.g. "DATA13600") is stored in name, as sent by
    the course-name field of /app/createCourse.
    """
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=20, blank=True)  # optional extra code
    instructor = models.ForeignKey(
        InstructorProfile, on_delete=models.PROTECT, related_name="courses"
    )
    meeting_days = models.CharField(max_length=10)  # e.g. "MWF", "TR"
    start_time = models.TimeField()
    end_time = models.TimeField()

    # One letter per weekday, in the order of datetime.weekday(): Monday = 0.
    DAY_LETTERS = "MTWRF"

    def meets_on_day(self, weekday):
        """Return True if the course meets on this weekday
        (0 = Monday ... 6 = Sunday). Weekends always return False."""
        if weekday < 0 or weekday > 4:
            return False
        return self.DAY_LETTERS[weekday] in self.meeting_days.upper()

    def __str__(self):
        return self.name


# ---------------------------------------------------------------------------
# Enrollment
# ---------------------------------------------------------------------------
class Enrollment(models.Model):
    """Junction table linking students to courses (many-to-many).

    Each row means "this student is enrolled in this course."
    A student cannot be enrolled in the same course twice.
    """
    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name="enrollments"
    )
    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="enrollments"
    )
    enrolled_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["student", "course"], name="unique_enrollment"
            )
        ]

    def __str__(self):
        return f"{self.student} in {self.course}"


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------
def generate_qr_code(length=16):
    """Return a random identifier of 16 printable ASCII characters
    (capital letters, lowercase letters, and digits) for a lecture's QR code."""
    chars = string.ascii_letters + string.digits
    return "".join(random.choices(chars, k=length))


class Lecture(models.Model):
    """A single class meeting of a course.

    Each lecture has a unique QR identifier (qr_code). It is either given by
    the instructor (the qrdata field of /app/createLecture) or generated at
    random. Students photograph that QR code to prove they attended.
    """
    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="lectures"
    )
    date = models.DateField()
    qr_code = models.CharField(max_length=255, unique=True, default=generate_qr_code)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.course.name} on {self.date}"


# ---------------------------------------------------------------------------
# QR Code Upload
# ---------------------------------------------------------------------------
class QRCodeUpload(models.Model):
    """A photo of a lecture's QR code, uploaded by a student.

    When the photo is uploaded, its QR code is decoded (decodeQR) and the
    text is stored in decoded_code. If the text matches a Lecture's
    qr_code, lecture is set to that lecture. If the image has no readable
    QR code, or the code matches no lecture, the upload is still kept as a
    record (for auditing), with lecture left empty.

    uploaded_at records when the photo was submitted (stored in UTC),
    so attendance can be checked against the course's meeting time.
    """
    student = models.ForeignKey(
        StudentProfile, on_delete=models.CASCADE, related_name="uploads"
    )
    lecture = models.ForeignKey(
        Lecture,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploads",
    )
    image = models.FileField(upload_to="qr_uploads/")
    decoded_code = models.CharField(max_length=255, blank=True)
    uploaded_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.student} upload at {self.uploaded_at}"


# ---------------------------------------------------------------------------
# Helper / API functions
# ---------------------------------------------------------------------------
def is_instructor(user):
    """Return True if this user is logged in and has an InstructorProfile."""
    return user.is_authenticated and InstructorProfile.objects.filter(user=user).exists()


def is_student(user):
    """Return True if this user is logged in and has a StudentProfile."""
    return user.is_authenticated and StudentProfile.objects.filter(user=user).exists()


def getUploadsForCourse(course):
    """Return the list of valid QRCodeUpload objects for a course.

    course is the course-number string, e.g. "DATA13600".

    An upload is valid if, in Chicago local time:
      1. it was made on a day the course meets, and
      2. its time of day is between the course's start_time and end_time
         (inclusive).
    Uploads are found through Upload -> Lecture -> Course, so uploads not
    linked to one of this course's lectures are left out.

    Returns an empty list if the course does not exist.
    """
    course = (course or "").strip()
    if not course:
        return []

    course_obj = Course.objects.filter(
        models.Q(name=course) | models.Q(code=course)
    ).first()
    if course_obj is None:
        return []

    uploads = (QRCodeUpload.objects
               .filter(lecture__course=course_obj)
               .select_related("student__user")
               .order_by("uploaded_at"))

    valid = []
    for upload in uploads:
        when = upload.uploaded_at
        if timezone.is_naive(when):  # treat a time with no zone as UTC
            when = timezone.make_aware(when, zoneinfo.ZoneInfo("UTC"))
        local = when.astimezone(CHICAGO)  # convert UTC to Chicago time

        if not course_obj.meets_on_day(local.weekday()):
            continue
        if course_obj.start_time <= local.time() <= course_obj.end_time:
            valid.append(upload)

    return valid


def decodeQR(image):
    """Return the text encoded in an image's QR code, or None.

    image is an image file: an uploaded file such as
    request.FILES["imageUpload"], or a file opened with open(path, "rb").

    Returns None, without raising an exception, if the file is not an image
    or no QR code can be read. If the plain image can't be decoded, it also
    tries a few cleaned-up versions (resized, higher contrast, pure black and
    white), which helps with blurry or low-quality photos.
    """
    # pyzbar is imported here, not at the top of the file, so that a missing
    # zbar library makes decodeQR return None instead of stopping Django.
    try:
        from pyzbar.pyzbar import decode, ZBarSymbol
    except Exception:
        logger.warning("pyzbar/zbar is not available; cannot decode QR codes.")
        return None

    try:
        img = Image.open(image)
        img.load()  # read the whole image now, while the file is open
    except Exception:
        return None  # not an image (or unreadable)
    finally:
        # Rewind the file, so Django can still save it after we've read it.
        try:
            image.seek(0)
        except Exception:
            pass

    try:
        img = ImageOps.exif_transpose(img)  # fix phone photos taken sideways
    except Exception:
        pass

    gray = img.convert("L")  # grayscale
    width, height = gray.size

    versions = [gray]
    for scale in (0.5, 2):
        new_w, new_h = int(width * scale), int(height * scale)
        if min(new_w, new_h) >= 50 and max(new_w, new_h) <= 4000:
            versions.append(gray.resize((new_w, new_h)))
    versions.append(ImageOps.autocontrast(gray))
    for cutoff in (100, 128, 160):
        versions.append(gray.point(lambda p, c=cutoff: 255 if p > c else 0))

    for version in versions:
        try:
            results = decode(version, symbols=[ZBarSymbol.QRCODE])
        except Exception:
            continue
        if results:
            return results[0].data.decode("utf-8", errors="replace")

    return None
