"""
views.py — HTTP request handlers for AttendanceChimp.

Each view corresponds to one URL endpoint.  Views receive an HTTP request,
interact with the database via models.py, and return an HTTP response.
"""

from django.shortcuts import render, redirect
from django.http import (HttpResponse, HttpResponseForbidden,
                         HttpResponseBadRequest, JsonResponse)
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django.contrib.auth.models import User
from django.contrib.auth import authenticate, login
from django.utils import timezone
from datetime import datetime
import zoneinfo
import json
import io

from .models import (InstructorProfile, StudentProfile, Course, Lecture,
                     QRCodeUpload, getUploadsForCourse, decodeQR)

CDT = zoneinfo.ZoneInfo("America/Chicago")


# ---------------------------------------------------------------------------
# Role helpers (used by the HW5+ endpoints)
# ---------------------------------------------------------------------------

def get_instructor(request):
    """Return the logged-in user's InstructorProfile, or None if they are
    not logged in or are not an instructor."""
    if not request.user.is_authenticated:
        return None
    return InstructorProfile.objects.filter(user=request.user).first()


def get_student(request):
    """Return the logged-in user's StudentProfile, or None if they are
    not logged in or are not a student."""
    if not request.user.is_authenticated:
        return None
    return StudentProfile.objects.filter(user=request.user).first()


def parse_time(value):
    """Turn a time string like '10:30' (or '10:30:00', '10:30 AM') into a
    time object. Returns None if the string can't be read."""
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M%p"):
        try:
            return datetime.strptime(value.strip(), fmt).time()
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# HW2  — index, time, sum
# ---------------------------------------------------------------------------

def index(request):
    """Render the home page with the current Chicago time and the logged-in user.

    Context passed to the template:
      current_time : the current time in Chicago, as HH:MM
      username     : the logged-in user's username, or None if nobody is logged in
    """
    current_time = datetime.now(CDT).strftime("%H:%M")

    if request.user.is_authenticated:
        username = request.user.username
    else:
        username = None

    context = {"current_time": current_time, "username": username}
    return render(request, 'app/index.html', context)



# ---------------------------------------------------------------------------
# HW4  — user creation
# ---------------------------------------------------------------------------

@require_GET
def new(request):
    """Show the sign-up form.

    Only GET requests are allowed. Any other method (such as POST) gets an
    error response (405 Method Not Allowed) instead of the form.
    """
    return render(request, 'app/new.html')


@csrf_exempt
@require_POST
def createUser(request):
    """Create a new user from POSTed sign-up data.

    Expects POST fields: user_name, email, password, is_student
    ("1" = student, anything else = instructor).

    Responses:
      200 : user and profile created, and the user is logged in
      400 : a field is missing, or the email or username is already taken
      405 : the request was not a POST (handled by @require_POST)
    """
    user_name = request.POST.get("user_name", "").strip()
    email = request.POST.get("email", "").strip()
    password = request.POST.get("password", "")
    is_student = request.POST.get("is_student", "1") in ("1", "true", "on")

    # All three fields are required.
    if not user_name or not email or not password:
        return HttpResponseBadRequest("user_name, email, and password are required.")

    # Reject duplicates instead of crashing.
    if User.objects.filter(email=email).exists():
        return HttpResponseBadRequest("A user with this email already exists.")
    if User.objects.filter(username=user_name).exists():
        return HttpResponseBadRequest("This username is already taken.")

    # Create the Django User (create_user stores the password securely).
    user = User.objects.create_user(username=user_name, email=email, password=password)

    # Create the matching profile.
    if is_student:
        StudentProfile.objects.create(user=user, student_id=f"{user.id:05d}")
    else:
        InstructorProfile.objects.create(user=user)

    # Sign the new user in, and report success.
    login(request, user)
    role = "student" if is_student else "instructor"
    return HttpResponse(f"Created {role} account for {user_name}.", status=200)


# ---------------------------------------------------------------------------
# HW5  — courses, lectures, QR uploads, dump
# ---------------------------------------------------------------------------

# Form checkbox names, and the letter each day gets in Course.meeting_days.
DAY_FIELDS = [("day-mon", "M"), ("day-tue", "T"), ("day-wed", "W"),
              ("day-thu", "R"), ("day-fri", "F")]


@require_GET
def new_course(request):
    """Show the form for creating a course (submits to /app/createCourse)."""
    return render(request, 'app/new_course.html')


@require_GET
def new_lecture(request):
    """Show the form for creating a lecture (submits to /app/createLecture).

    The form lists existing courses by name to choose from.
    """
    courses = Course.objects.order_by("name")
    return render(request, 'app/new_lecture.html', {"courses": courses})


@require_GET
def new_qr_upload(request):
    """Show the form for uploading a QR-code photo (submits to
    /app/createQRCodeUpload)."""
    return render(request, 'app/new_qr_upload.html')


@csrf_exempt
@require_POST
def createCourse(request):
    """Create a course taught by the logged-in instructor.

    POST fields: course-name, start-time, end-time, and one or more of
    day-mon, day-tue, day-wed, day-thu, day-fri.

    Responses:
      200 : course created
      400 : name or times missing or unreadable
      401 : not logged in as an instructor (nothing is saved)
    """
    instructor = get_instructor(request)
    if instructor is None:
        return HttpResponse("Only logged-in instructors can create courses.", status=401)

    name = request.POST.get("course-name", "").strip()
    start_time = parse_time(request.POST.get("start-time", ""))
    end_time = parse_time(request.POST.get("end-time", ""))
    if not name or start_time is None or end_time is None:
        return HttpResponseBadRequest(
            "course-name, start-time, and end-time are required (times as HH:MM).")

    # A checked box sends its field (e.g. day-mon=on). Build a string like "MWF".
    meeting_days = "".join(
        letter for field, letter in DAY_FIELDS
        if request.POST.get(field, "").lower() not in ("", "0", "false", "off", "no")
    )

    course = Course.objects.create(
        name=name,
        code="",
        instructor=instructor,
        meeting_days=meeting_days,
        start_time=start_time,
        end_time=end_time,
    )
    return HttpResponse(f"Created course {course.name}.", status=200)


@csrf_exempt
@require_POST
def createLecture(request):
    """Create a lecture, dated today, for the course named in 'choice'.

    POST fields:
      choice : the course name
      qrdata : (optional) the lecture's QR identifier. If it is missing or
               blank, a random 16-character identifier is generated.

    Responses:
      200 : lecture created
      400 : no course with that name, or another lecture already uses qrdata
      401 : not logged in as an instructor (nothing is saved)
    """
    if get_instructor(request) is None:
        return HttpResponse("Only logged-in instructors can create lectures.", status=401)

    choice = request.POST.get("choice", "").strip()
    course = Course.objects.filter(name=choice).order_by("-id").first()
    if course is None:
        return HttpResponseBadRequest(f"No course named '{choice}'.")

    qrdata = request.POST.get("qrdata", "").strip()
    if qrdata:
        # QR identifiers must be unique: reject a repeat instead of crashing.
        if Lecture.objects.filter(qr_code=qrdata).exists():
            return HttpResponseBadRequest(f"A lecture with QR identifier '{qrdata}' already exists.")
        lecture = Lecture.objects.create(course=course, date=datetime.now(CDT).date(),
                                         qr_code=qrdata)
    else:
        # The model's default (generate_qr_code) makes a random 16-character code.
        lecture = Lecture.objects.create(course=course, date=datetime.now(CDT).date())

    return HttpResponse(
        f"Created lecture for {course.name} on {lecture.date} (QR code {lecture.qr_code}).",
        status=200)


@csrf_exempt
@require_POST
def createQRCodeUpload(request):
    """Save a QR-code photo uploaded by the logged-in student, and match it
    to a lecture.

    POST file field: imageUpload. The student and the upload time come from
    the logged-in user and the current time.

    The image's QR code is decoded with decodeQR. If its text matches a
    lecture's QR identifier, the upload is linked to that lecture. Every
    upload is stored, even invalid ones (for auditing), before responding.

    Responses:
      200 : {"status": "ok"}  — QR code matched a lecture; upload linked to it
      400 : {"error": "Invalid QR code"}  — no readable QR code, or it matches
            no lecture; the upload is still stored, with no lecture link
      400 : no file was sent
      401 : not logged in as a student (nothing is saved)
    """
    student = get_student(request)
    if student is None:
        return HttpResponse("Only logged-in students can upload QR codes.", status=401)

    image = request.FILES.get("imageUpload")
    if image is None:
        return HttpResponseBadRequest("No file found in field 'imageUpload'.")

    decoded = decodeQR(image)  # the QR code's text, or None
    lecture = None
    if decoded is not None:
        lecture = Lecture.objects.filter(qr_code=decoded).first()

    # Store the upload first, whether or not it is valid.
    upload = QRCodeUpload.objects.create(
        student=student,
        lecture=lecture,
        image=image,
        decoded_code=decoded or "",
    )

    if lecture is None:
        return JsonResponse({"error": "Invalid QR code"}, status=400)
    return JsonResponse({"status": "ok", "lecture_id": lecture.id, "upload_id": upload.id},
                        status=200)


@require_GET
def dumpUploads(request):
    """Return all uploads as a JSON list (instructors only).

    Example: [{"username": "alice", "upload_time": "2026-11-09 10:30:00"}, ...]
    Times are shown in Chicago time.

    Responses:
      200 : JSON list (empty if there are no uploads)
      401 : not logged in as an instructor
    """
    if get_instructor(request) is None:
        return HttpResponse("Only logged-in instructors can view uploads.", status=401)

    uploads = QRCodeUpload.objects.select_related("student__user").order_by("uploaded_at")
    data = [
        {
            "username": upload.student.user.username,
            "upload_time": timezone.localtime(upload.uploaded_at).strftime("%Y-%m-%d %H:%M:%S"),
        }
        for upload in uploads
    ]
    return JsonResponse(data, safe=False)


# ---------------------------------------------------------------------------
# HW6  — getUploads
# ---------------------------------------------------------------------------

@require_GET
def getUploads(request):
    """Return the valid uploads for one course as a JSON list (instructors only).

    Usage: GET /app/getUploads?course=DATA13600

    "Valid" is decided by getUploadsForCourse in models.py: made on a day the
    course meets, between its start and end time, in Chicago time.

    Responses:
      200 : JSON list like [{"username": "alice", "upload_time": "2024-11-05 10:30:00"}]
            (an empty list if the course does not exist)
      400 : {"error": "Missing course parameter"}
      401 : not logged in as an instructor
    """
    if get_instructor(request) is None:
        return HttpResponse("Only logged-in instructors can view uploads.", status=401)

    course = request.GET.get("course", "").strip()
    if not course:
        return JsonResponse({"error": "Missing course parameter"}, status=400)

    data = [
        {
            "username": upload.student.user.username,
            "upload_time": timezone.localtime(upload.uploaded_at).strftime("%Y-%m-%d %H:%M:%S"),
        }
        for upload in getUploadsForCourse(course)
    ]
    return JsonResponse(data, safe=False)
