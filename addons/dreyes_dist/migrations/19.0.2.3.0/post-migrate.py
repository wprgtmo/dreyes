# -*- coding: utf-8 -*-
"""Move the last legacy tax permits (res.partner.tax_permit_attachment_id) to the permit history.

The field is removed in this version; its column is still there until the end of the
upgrade, so it is read with SQL. Attachments are never deleted.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = 'res_partner' AND column_name = 'tax_permit_attachment_id'
    """)
    if not cr.fetchone():
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("SELECT id, tax_permit_attachment_id FROM res_partner WHERE tax_permit_attachment_id IS NOT NULL")
    moved = kept = 0
    for partner_id, attachment_id in cr.fetchall():
        attachment = env["ir.attachment"].browse(attachment_id).exists()
        if not attachment:
            continue
        partner = env["res.partner"].browse(partner_id).commercial_partner_id
        profiles = env["dreyes.distributor.profile"].with_context(active_test=False).search([
            ("partner_id", "=", partner.id),
        ], order="id")
        if not profiles:
            _keep_on_partner(env, partner, attachment)
            kept += 1
            continue
        # Same ownership and visibility as a permit uploaded from the portal.
        attachment.write({"res_model": profiles._name, "res_id": profiles[0].id, "public": False})
        for profile in profiles.filtered(lambda p: attachment not in p.permit_ids.attachment_id):
            permit = env["dreyes.distributor.permit"].create({
                "profile_id": profile.id, "attachment_id": attachment.id,
                "filename": attachment.name, "mimetype": attachment.mimetype,
                "uploaded_by_id": SUPERUSER_ID,
            })
            if not profile.current_permit_id:
                profile.current_permit_id = permit
            moved += 1
    _logger.info("dreyes_dist: %s legacy tax permits moved to the permit history, %s kept on customers "
                 "without a distributor profile", moved, kept)


def _keep_on_partner(env, partner, attachment):
    """No profile to hold the permit yet: keep it, private, in the customer's chatter."""
    _logger.warning("dreyes_dist: customer %s has a legacy tax permit (attachment %s) but no distributor "
                    "profile; it is kept in the customer's chatter", partner.id, attachment.id)
    attachment.write({"res_model": partner._name, "res_id": partner.id, "public": False})
    if env["mail.message"].search_count([
            ("model", "=", partner._name), ("res_id", "=", partner.id), ("attachment_ids", "in", attachment.ids)]):
        return
    partner.message_post(
        body="Tax permit anterior conservado al retirar el campo del contacto. "
             "Súbalo al expediente de distribuidor cuando se cree.",
        attachment_ids=attachment.ids, message_type="comment", subtype_xmlid="mail.mt_note",
    )
