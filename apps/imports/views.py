from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import get_language, ngettext
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.trips.selectors import default_city

from . import services
from .forms import UploadForm
from .models import ImportBatch, ImportRow
from .takeout import MAX_UPLOAD_BYTES


def _batch_for(user, pk):
    """Someone else's import looks like it doesn't exist."""
    return get_object_or_404(ImportBatch.objects.filter(user=user), pk=pk)


@login_required
@require_http_methods(["GET", "POST"])
def upload(request):
    # Refused before the body is read, so an oversized upload costs no memory or disk.
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    if request.method == "POST" and length > MAX_UPLOAD_BYTES + 64 * 1024:
        messages.error(request, _("The file is too big. The limit is 20 MB."))
        return redirect("imports:upload")
    form = UploadForm(
        request.POST or None,
        request.FILES or None,
        initial={"city_hint": default_city(request.user)},
    )
    if request.method == "POST" and form.is_valid():
        upload = form.cleaned_data["file"]
        try:
            batch = services.start_import(
                request.user,
                file_name=upload.name,
                data=upload.read(),
                city_hint=form.cleaned_data["city_hint"],
                language=get_language(),
            )
        except services.AlreadyImported as already:
            messages.info(request, _("You already imported this file. Here's how it went."))
            return redirect("imports:batch", pk=already.batch.pk)
        except services.ImportFailed as error:
            form.add_error("file", str(error))
        else:
            return redirect("imports:batch", pk=batch.pk)
    return render(
        request,
        "imports/upload.html",
        {"form": form, "batches": ImportBatch.objects.filter(user=request.user)[:5]},
    )


def _progress_context(batch):
    return {"batch": batch, "counts": services.summary(batch)}


@login_required
def batch_detail(request, pk):
    batch = _batch_for(request.user, pk)
    rows = batch.rows.select_related("saved_place__place")
    return render(
        request,
        "imports/batch.html",
        {
            **_progress_context(batch),
            "review": rows.filter(state=ImportRow.State.REVIEW),
            "lists": services.list_overview(batch),
            "added": rows.filter(state=ImportRow.State.ADDED),
        },
    )


@login_required
@require_POST
def batch_step(request, pk):
    """Match the next few entries. The page calls this again and again while entries wait."""
    batch = _batch_for(request.user, pk)
    available = services.process_some(batch)
    if not request.headers.get("HX-Request"):
        if not available:
            messages.error(
                request, _("The map's search isn't available right now. Try again later.")
            )
        return redirect("imports:batch", pk=batch.pk)
    context = {**_progress_context(batch), "search_unavailable": not available}
    response = render(request, "imports/_progress.html", context)
    if context["counts"]["pending"] == 0:
        # Everything is matched, so show the whole page with its review list.
        response["HX-Refresh"] = "true"
    return response


@login_required
@require_POST
def resolve_row(request, pk, row_pk):
    batch = _batch_for(request.user, pk)
    row = get_object_or_404(batch.rows, pk=row_pk)
    try:
        services.resolve(row, choice=request.POST.get("choice", ""))
    except services.ImportFailed as error:
        messages.error(request, str(error))
    return redirect(reverse("imports:batch", args=[batch.pk]) + "#review")


@login_required
@require_POST
def confirm_lists(request, pk):
    """Save each list's city and start matching."""
    batch = _batch_for(request.user, pk)
    names = list(batch.list_cities or {})
    cities = {}
    for index, name in enumerate(names):
        cities[name] = request.POST.get(f"city-{index}", "")
    services.confirm_lists(batch, cities)
    return redirect("imports:batch", pk=batch.pk)


@login_required
@require_POST
def rematch_list(request, pk):
    """Search one list's unsure and unmatched entries again, in the city given."""
    batch = _batch_for(request.user, pk)
    try:
        count = services.rematch_list(
            batch,
            list_name=request.POST.get("list_name", ""),
            city=request.POST.get("city", ""),
        )
    except services.ImportFailed as error:
        messages.error(request, str(error))
    else:
        messages.success(
            request,
            ngettext(
                "%(count)s place will be searched again.",
                "%(count)s places will be searched again.",
                count,
            )
            % {"count": count},
        )
    return redirect("imports:batch", pk=batch.pk)
