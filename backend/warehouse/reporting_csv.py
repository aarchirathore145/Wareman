"""CSV format shared by the authenticated reporting downloads."""

import csv

from django.http import HttpResponse


def spreadsheet_value(value):
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@"))
    ):
        return "'" + value
    return value


def report_csv(filename, metadata, headings, records):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    writer = csv.writer(response)
    for key, value in metadata.items():
        writer.writerow([key, spreadsheet_value(value)])
    writer.writerow([])
    writer.writerow(headings)
    writer.writerows([spreadsheet_value(value) for value in row] for row in records)
    return response
