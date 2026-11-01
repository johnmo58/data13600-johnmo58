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
from datetime import datetime
import zoneinfo
import json
import io

# from .models import (InstructorProfile, StudentProfile, Course, Enrollment,
#                      Lecture, QRCodeUpload, is_instructor, is_student,
#                      getUploadsForCourse)
from .models import InstructorProfile, StudentProfile

CDT = zoneinfo.ZoneInfo("America/Chicago")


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



# ---------------------------------------------------------------------------
# HW6  — getUploads
# ---------------------------------------------------------------------------