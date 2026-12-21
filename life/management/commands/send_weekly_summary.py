from datetime import timedelta
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.core.management.base import BaseCommand
from django.db.models import Sum
from django.template.loader import render_to_string
from django.utils import timezone
from email.utils import formataddr

from life.models import Activity, ActivityGoal
import constance


def format_duration(minutes):
    """Zamienia minuty na czytelny format, np. 135 -> '2 godz. 15 min'."""
    hours, mins = divmod(minutes or 0, 60)
    if hours and mins:
        return f"{hours} godz. {mins} min"
    if hours:
        return f"{hours} godz."
    return f"{mins} min"


class Command(BaseCommand):
    help = "Wysyła tygodniowe podsumowanie czasu nauki na e-mail (HTML + tekst)."

    def handle(self, *args, **options):
        recipient = constance.config.EMAIL_RECIPIENT
        today = timezone.localdate()
        days_since_saturday = (today.weekday() + 2) % 7 or 7
        end_date = today - timedelta(days=days_since_saturday)  # ostatnia zakończona sobota
        start_date = end_date - timedelta(days=6)               # poprzedzająca ją niedziela

        # 1. Pobranie aktywności i podsumowanie po kategorii
        weekly_activities = Activity.objects.filter(
            date__range=[start_date, end_date]
        )
        total_minutes = (
            weekly_activities.aggregate(total=Sum("duration"))["total"] or 0
        )

        by_category_qs = (
            weekly_activities.values("name__name")
            .annotate(category_total=Sum("duration"))
            .order_by("-category_total")
        )

        categories = []
        for item in by_category_qs:
            cat_mins = item["category_total"]
            share = round((cat_mins / total_minutes) * 100) if total_minutes > 0 else 0
            categories.append(
                {
                    "name": item["name__name"],
                    "minutes": cat_mins,
                    "duration_str": format_duration(cat_mins),
                    "share_percent": share,
                    "bar_width": max(share, 2) if cat_mins > 0 else 0,
                }
            )

        # 2. Pobranie aktywnych celów
        active_goals_qs = ActivityGoal.objects.filter(
            start_date__lte=end_date,
            end_date__gte=start_date,
        ).select_related("activity")

        goals = []
        for goal in active_goals_qs:
            goal_progress = (
                Activity.objects.filter(
                    name=goal.activity,
                    date__range=[goal.start_date, goal.end_date],
                ).aggregate(total=Sum("duration"))["total"]
                or 0
            )
            percent = (
                round((goal_progress / goal.goal_duration) * 100, 1)
                if goal.goal_duration > 0
                else 0
            )
            goals.append(
                {
                    "activity_name": goal.activity.name,
                    "description": goal.description,
                    "progress_str": format_duration(goal_progress),
                    "goal_str": format_duration(goal.goal_duration),
                    "percent": percent,
                    "bar_width": min(round(percent), 100),
                    "is_completed": percent >= 100,
                    "end_date": goal.end_date,
                }
            )

        # 3. Kontekst dla szablonu HTML
        context = {
            "start_date": start_date,
            "end_date": end_date,
            "total_minutes": total_minutes,
            "total_duration_str": format_duration(total_minutes),
            "categories": categories,
            "goals": goals,
        }

        html_content = render_to_string(
            "activities/email.html", context
        )

        # 4. Zapasowa wersja tekstowa (dla klientów bez HTML)
        text_lines = [
            f"Podsumowanie nauki ({start_date.strftime('%d.%m.%Y')} - {end_date.strftime('%d.%m.%Y')})",
            f"Łączny czas: {format_duration(total_minutes)} ({total_minutes} min)",
            "",
            "Kategorie:",
        ]
        if categories:
            for c in categories:
                text_lines.append(f"- {c['name']}: {c['duration_str']} ({c['share_percent']}%)")
        else:
            text_lines.append("- Brak aktywności w tym tygodniu.")

        if goals:
            text_lines.append("")
            text_lines.append("Aktywne cele:")
            for g in goals:
                text_lines.append(
                    f"- {g['activity_name']}: {g['progress_str']} / {g['goal_str']} [{g['percent']}%]"
                )

        text_content = "\n".join(text_lines)

        # 5. Wysyłka maila
        subject = f"Podsumowanie nauki ({start_date.strftime('%d.%m')} - {end_date.strftime('%d.%m.%Y')})"
        from_email = formataddr(("Ogarniacz", constance.config.DEFAULT_FROM_EMAIL))

        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=from_email,
            to=[recipient],
        )
        msg.attach_alternative(html_content, "text/html")
        msg.send(fail_silently=False)

        self.stdout.write(
            self.style.SUCCESS(f"Podsumowanie HTML zostało wysłane na adres: {recipient}")
        )