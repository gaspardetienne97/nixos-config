# Run by paperless-setup.service through `paperless-manage shell -c`, as the
# paperless user, on every deploy. Idempotent: it creates what is missing and
# puts back what drifted, and never deletes documents or anything else.
#
# - user `sba` (the Second Brain Assistant): view, add and change documents,
#   tags, correspondents and document types. No delete permission anywhere.
#   Its API token is SBA_PAPERLESS_TOKEN (sops sba/paperless_token).
# - tag `shared`: documents work clients may read (untagged = personal).
# - workflow "sba access": every new document, whatever the route, is
#   viewable and changeable by `sba`.
# - workflow "AI suggestions": every new document gets the built-in AI's
#   title, tags, correspondent, document type and date.
# - PAPERLESS_OWNER (the owner's Authentik username) becomes superuser once
#   that account exists (after their first sign-in).
import os

from django.contrib.auth.models import Permission, User
from documents.models import Tag, Workflow, WorkflowAction, WorkflowTrigger
from rest_framework.authtoken.models import Token

token = os.environ["SBA_PAPERLESS_TOKEN"].strip()
owner = os.environ.get("PAPERLESS_OWNER", "").strip()
if len(token) < 32:
    raise SystemExit("SBA_PAPERLESS_TOKEN is missing or too short")

sba, _ = User.objects.get_or_create(username="sba", defaults={"first_name": "Second Brain Assistant"})
if sba.has_usable_password():
    sba.set_unusable_password()
sba.is_superuser = sba.is_staff = False
sba.is_active = True
sba.save()

codenames = [
    f"{verb}_{model}"
    for model in ("document", "tag", "correspondent", "documenttype")
    for verb in ("view", "add", "change")
] + ["view_uisettings"]
perms = list(Permission.objects.filter(codename__in=codenames))
missing = set(codenames) - {p.codename for p in perms}
if missing:
    raise SystemExit(f"permissions not found: {sorted(missing)}")
sba.user_permissions.set(perms)  # exactly these: anything else (delete) is removed

Token.objects.filter(user=sba).exclude(key=token).delete()
Token.objects.get_or_create(user=sba, key=token)

Tag.objects.get_or_create(name="shared", defaults={"matching_algorithm": Tag.MATCH_NONE, "color": "#2f7d32"})

def workflow(name, order, action_fields):
    wf, _ = Workflow.objects.get_or_create(name=name, defaults={"order": order})
    wf.order, wf.enabled = order, True
    wf.save()
    # Its default sources are all four: consume folder, API, mail, web UI.
    trigger = wf.triggers.first() or WorkflowTrigger.objects.create(
        type=WorkflowTrigger.WorkflowTriggerType.DOCUMENT_ADDED
    )
    trigger.type = WorkflowTrigger.WorkflowTriggerType.DOCUMENT_ADDED
    trigger.save()
    wf.triggers.set([trigger])
    action = wf.actions.first() or WorkflowAction.objects.create(type=action_fields["type"])
    for key, value in action_fields.items():
        setattr(action, key, value)
    action.save()
    wf.actions.set([action])
    return action


access = workflow("sba access", 0, {"type": WorkflowAction.WorkflowActionType.ASSIGNMENT})
access.assign_view_users.set([sba])
access.assign_change_users.set([sba])

workflow(
    "AI suggestions",
    10,
    {
        "type": WorkflowAction.WorkflowActionType.APPLY_AI_SUGGESTIONS,
        "ai_suggestion_fields": ["title", "tags", "correspondent", "document_type", "created"],
        "ai_create_missing": True,
        "ai_overwrite_existing": False,
    },
)

if owner:
    promoted = User.objects.filter(username=owner).update(is_superuser=True, is_staff=True)
    print(f"owner {owner}: {'superuser' if promoted else 'not signed in yet'}")
    if not promoted:
        others = list(User.objects.exclude(username__in=["sba", "admin", "AnonymousUser"]).values_list("username", flat=True))
        print(f"other accounts: {others or 'none'}")
print("paperless setup done")
