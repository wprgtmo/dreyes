# -*- coding: utf-8 -*-
"""Keep the audit trail of the historical approval before its fields are removed.

The historical_* fields of dreyes.distributor.profile are removed in this version; their
columns are still there until the end of the upgrade, so they are read with SQL. Each
imported profile gets a note with the origin, the reason and who approved it, and the
original import row as a private JSON file.
"""
import logging

from markupsafe import Markup

from odoo import SUPERUSER_ID, api, fields

_logger = logging.getLogger(__name__)

COLUMNS = ("historical_import_source", "historical_import_data", "historical_approval_reason",
           "historical_approved_at", "historical_approved_by_id")
FILENAME = "importacion_historica.json"


def migrate(cr, version):
    cr.execute("""
        SELECT column_name FROM information_schema.columns
         WHERE table_name = 'dreyes_distributor_profile' AND column_name IN %s
    """, (COLUMNS,))
    if {row[0] for row in cr.fetchall()} != set(COLUMNS):
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("""
        SELECT id, historical_import_source, historical_import_data, historical_approval_reason,
               historical_approved_at, historical_approved_by_id
          FROM dreyes_distributor_profile
         WHERE historical_import_source IS NOT NULL OR historical_import_data IS NOT NULL
            OR historical_approval_reason IS NOT NULL OR historical_approved_at IS NOT NULL
         ORDER BY id
    """)
    Profile = env["dreyes.distributor.profile"].with_context(active_test=False, mail_notrack=True)
    Attachment = env["ir.attachment"]
    kept = 0
    for profile_id, source, data, reason, approved_at, approved_by_id in cr.fetchall():
        profile = Profile.browse(profile_id).exists()
        if not profile or Attachment.search_count([
                ("res_model", "=", profile._name), ("res_id", "=", profile.id), ("name", "=", FILENAME)]):
            continue
        approved_by = env["res.users"].browse(approved_by_id).exists() if approved_by_id else env["res.users"]
        lines = [
            ("Origen de la importación", source),
            ("Motivo de la aprobación histórica", reason),
            ("Aprobado (histórico) el", approved_at and fields.Datetime.to_string(approved_at)),
            ("Aprobado (histórico) por", approved_by.name),
        ]
        body = Markup("<p>Aprobación histórica (funcionalidad retirada). Datos conservados:</p><ul>%s</ul>") % Markup(
            "").join(Markup("<li><b>%s:</b> %s</li>") % (label, value) for label, value in lines if value)
        # The original import row; it also marks the profile as done if the migration runs again.
        attachment = Attachment.create({
            "name": FILENAME, "raw": (data or "null").encode(), "mimetype": "application/json",
            "res_model": profile._name, "res_id": profile.id, "public": False,
        })
        profile.message_post(body=body, attachment_ids=attachment.ids,
                             message_type="comment", subtype_xmlid="mail.mt_note")
        kept += 1
    _logger.info("dreyes_dist_clients: historical approval data kept in the chatter of %s profiles", kept)
