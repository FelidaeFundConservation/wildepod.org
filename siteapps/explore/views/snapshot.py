# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

import json

from braces.views import StaffuserRequiredMixin
from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.files.base import File as DjangoFile
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import BooleanField, Case, Count, When
from django.http.response import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.urls.base import reverse_lazy
from django.utils.dateparse import parse_datetime
from django.views.generic import FormView, ListView, View
from explore.forms import CreateSnapshotForm
from explore.models import Snapshot
from exports.views import start_export
from images.models import Image, Upload

MAX_VOTES_PER_IMAGE = 3


class SnapshotCreateView(LoginRequiredMixin, StaffuserRequiredMixin, FormView):
    login_url = settings.LOGIN_URL
    template_name = "explore/snapshots/create.html"
    form_class = CreateSnapshotForm
    success_url = reverse_lazy("explore:data_snapshots")

    def handle_no_permission(self, request=None):
        from django.contrib.auth.mixins import AccessMixin

        return AccessMixin.handle_no_permission(self)

    def post(self, request, *args, **kwargs):
        form = CreateSnapshotForm(request.POST)

        if form.is_valid():
            # The export runs in-process; there is no Cloud Tasks queue behind it.
            payload = {"user": self.request.user.pk}
            start_date = form.cleaned_data["start_date"]
            if start_date:
                payload["start_date"] = start_date.strftime(settings.EXPORT_DATE_FORMAT)
            end_date = form.cleaned_data["end_date"]
            if end_date:
                payload["end_date"] = end_date.strftime(settings.EXPORT_DATE_FORMAT)
            macrosites = form.cleaned_data["macrosites"]
            if macrosites:
                payload["macrosites"] = []
                for site in macrosites:
                    payload["macrosites"].append(site.pk)

            start_export(payload)

        return redirect("explore:data_snapshots")


class SnapshotListView(LoginRequiredMixin, StaffuserRequiredMixin, ListView):
    login_url = settings.LOGIN_URL
    template_name = "explore/snapshots/list.html"
    model = Snapshot

    def handle_no_permission(self, request=None):
        from django.contrib.auth.mixins import AccessMixin

        return AccessMixin.handle_no_permission(self)


class PreviewSnapshotImagesView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        success = True

        start_date = request.POST.get("startDate")
        end_date = request.POST.get("endDate")
        macrosites = request.POST.get("macrosites")

        upload_kwargs = {}
        image_kwargs = {}

        if macrosites:
            macrosites = json.loads(macrosites)
            upload_kwargs["camera_station__micro_site__macro_site__id__in"] = macrosites
        else:
            return JsonResponse({"success": success, "uploads": []})

        if start_date:
            upload_kwargs["images__trigger_timestamp__gte"] = start_date
            image_kwargs["trigger_timestamp__gte"] = start_date
        if end_date:
            upload_kwargs["images__trigger_timestamp__lt"] = end_date
            image_kwargs["trigger_timestamp__lt"] = end_date

        # Get uploads from macrosite
        uploads = (
            Upload.objects.filter(**upload_kwargs)
            .distinct()
            .values(
                "id",
                "date_retrieved",
                "camera_station__micro_site__name",
                "camera_station__station_id",
                "volunteer__name",
                "time_correction",
            )
        )

        upload_info = []

        for upload in uploads:
            has_time_correction = bool(upload["time_correction"])
            images = Image.objects.filter(**image_kwargs, upload__id=upload["id"])

            upload_info.append(
                {
                    "uploadId": upload["id"],
                    "retrievalDate": upload["date_retrieved"].strftime("%B %d, %Y"),
                    "microsite": upload["camera_station__micro_site__name"],
                    "cameraStation": upload["camera_station__station_id"],
                    "volunteer": upload["volunteer__name"],
                    "imageCount": images.count(),
                    "hasTimeCorrection": has_time_correction,
                    "timeCorrectionApplied": (
                        not images.filter(time_correction_applied=False).exists() if has_time_correction else True
                    ),
                }
            )

        return JsonResponse({"success": success, "uploads": upload_info})
