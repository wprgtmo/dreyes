# -*- coding: utf-8 -*-
import base64
import io
import re

from PIL import Image, UnidentifiedImageError
from werkzeug.utils import secure_filename

from odoo import _, fields, http
from odoo.addons.dreyes_portal.controllers.main import (
    DreyesPortalController, DreyesPortalHome, DreyesPortalRedirectMixin, DreyesPortalSignup,
)
from odoo.addons.website_sale.controllers.main import WebsiteSale
from odoo.addons.website_sale.controllers.cart import Cart
from odoo.addons.website_sale.models.website import PRICELIST_SESSION_CACHE_KEY
from odoo.exceptions import UserError, ValidationError
from odoo.http import content_disposition, request
from ..models.website import PREVIEW_PRICELIST_SESSION_KEY
from odoo.tools import email_normalize
from odoo.tools.image import image_process


MAX_COMPANY_LOGO_SIZE = 5 * 1024 * 1024
MAX_TAX_PERMIT_SIZE = 15 * 1024 * 1024
ALLOWED_TAX_PERMIT_EXTENSIONS = {"pdf", "jpg", "jpeg", "png"}
PROFILE_URL = "/my/distributor-profile"


class DreyesDistRedirectMixin(DreyesPortalRedirectMixin):
    def _is_extended_signup_enabled(self):
        website = getattr(request, "website", False)
        return bool(website and website._dreyes_is_distribution_site())

    def _requires_profile_prompt(self, user):
        if not self._is_extended_signup_enabled() or not user._is_portal():
            return False
        profile = request.website._dreyes_profile_for_partner(user.partner_id, create=True)
        return profile.state == "no_profile"

    def _get_user_home_url(self, user):
        if self._requires_profile_prompt(user):
            return PROFILE_URL
        return super()._get_user_home_url(user)

    def _get_signup_redirect_url(self, user):
        if self._requires_profile_prompt(user):
            return PROFILE_URL
        return super()._get_signup_redirect_url(user)


class DreyesDistPortalController(DreyesDistRedirectMixin, DreyesPortalController):
    @http.route("/", type="http", auth="public", website=True)
    def index(self, **kwargs):
        return super().index(**kwargs)


class DreyesDistPortalHome(DreyesDistRedirectMixin, DreyesPortalHome):
    def _login_redirect(self, uid, redirect=None):
        user = request.env["res.users"].sudo().browse(uid)
        if self._requires_profile_prompt(user):
            redirect = PROFILE_URL
        return super()._login_redirect(uid, redirect=redirect)


class DreyesDistPortalSignup(DreyesDistRedirectMixin, DreyesPortalSignup):
    @http.route()
    def web_auth_signup(self, *args, **kw):
        if request.httprequest.method == "POST" and self._is_extended_signup_enabled():
            qcontext = self.get_auth_signup_qcontext()
            if not qcontext.get("token") and qcontext.get("signup_enabled") and "error" not in qcontext:
                response = self._dreyes_signup_existing_customer(qcontext)
                if response:
                    return response
        return super().web_auth_signup(*args, **kw)

    def _dreyes_signup_existing_customer(self, qcontext):
        """A customer registered from the backend signs up with its email.

        Creating an account would duplicate the customer, and linking it directly would
        let anyone claim a customer by typing its email. Instead the invitation is sent
        to that address: only its owner can activate the access.
        """
        email = email_normalize(qcontext.get("login") or "")
        profiles = request.website._dreyes_signup_customer_profiles(email)
        if not profiles:
            return None
        Users = request.env["res.users"].sudo().with_context(active_test=False)
        if Users.search_count([("login", "=", email)]):
            return None  # The native flow reports the existing account.
        message = _("Ya existe un cliente con el email %s. Contáctenos para recibir su acceso al portal.", email)
        if len(profiles) == 1:
            try:
                # All or nothing: a failed invitation leaves no contact or email behind.
                with request.env.cr.savepoint():
                    profiles._dreyes_invite_contact(profiles._dreyes_portal_contact(email))
                message = _("Ya es cliente: le enviamos un email a %s para activar su acceso al portal.", email)
            except UserError:
                pass
        qcontext["message"] = message
        return request.render("dreyes_dist.signup_existing_customer", qcontext)


class DreyesDistProfile(http.Controller):
    def _profile(self):
        return request.website._dreyes_current_profile(create=True)

    def _person(self, profile, create=False):
        """The signed-in person: their own contact, or the customer while it is still a person.

        A user created on the company itself (older invitations) has no person record:
        its names and email live on the company's primary contact, created on save.
        """
        person = request.env.user.partner_id.sudo()
        if person.commercial_partner_id != profile.partner_id:
            person = profile.partner_id.sudo()
        if person.is_company:
            person = profile._dreyes_portal_contact() if create else (profile._dreyes_primary_contact() or person)
        return person

    def _values(self, profile, error=None):
        partner = profile.partner_id
        person = self._person(profile)
        country = request.env.ref("base.us")
        state_label = dict(profile._fields["state"].selection).get(profile.state)
        return {
            "profile": profile,
            "profile_state": profile.state,
            "profile_state_label": state_label,
            "legal_business_name": profile.legal_business_name or "",
            "ein_masked": "***-**-%s" % profile.ein[-4:] if profile.ein else "",
            "tax_permit_number": profile.tax_permit_number or "",
            "first_name": person.first_name or "", "last_name": person.last_name or "",
            "email": person.email or request.env.user.login or "",
            "street": partner.street or "", "street2": partner.street2 or "",
            "city": partner.city or "", "state_id": str(partner.state_id.id) if partner.state_id.country_id == country else "",
            "postal_code": partner.zip or "",
            "phone": partner.phone or "", "join_community": person.join_community,
            "company_logo": profile.company_logo,
            "states": request.env["res.country.state"].sudo().search([("country_id", "=", country.id)]),
            "error": error,
        }

    def _normalized_digits(self, value, length, label, required=False):
        value = (value or "").strip()
        if not value:
            if required:
                raise UserError(_("%s es obligatorio.") % label)
            return False
        digits = re.sub(r"[\s-]", "", value)
        if not digits.isdigit() or len(digits) != length:
            raise UserError(_("%s debe contener exactamente %s dígitos.") % (label, length))
        return digits

    def _read_upload(self):
        upload = request.httprequest.files.get("tax_permit")
        if not upload or not upload.filename:
            return False
        filename = secure_filename(upload.filename)
        extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if extension not in ALLOWED_TAX_PERMIT_EXTENSIONS:
            raise UserError(_("El tax permit debe ser un archivo PDF, JPG, JPEG o PNG."))
        data = upload.read(MAX_TAX_PERMIT_SIZE + 1)
        if not data:
            raise UserError(_("El archivo del tax permit está vacío."))
        if len(data) > MAX_TAX_PERMIT_SIZE:
            raise UserError(_("El tax permit debe pesar 15 MB o menos."))
        return {"filename": filename, "data": data, "mimetype": upload.mimetype}

    def _read_company_logo(self):
        upload = request.httprequest.files.get("company_logo")
        if not upload or not upload.filename:
            return False
        data = upload.read(MAX_COMPANY_LOGO_SIZE + 1)
        if len(data) > MAX_COMPANY_LOGO_SIZE:
            raise UserError(_("El logo debe pesar 5 MB o menos."))
        try:
            image = Image.open(io.BytesIO(data))
            if image.format not in {"PNG", "JPEG", "WEBP"}:
                raise UserError(_("El logo debe ser una imagen PNG, JPG o WEBP."))
            image.close()
            normalized = image_process(data, size=(512, 512), verify_resolution=True, output_format="PNG")
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
            raise UserError(_("Seleccione una imagen válida para el logo.")) from exc
        return base64.b64encode(normalized)

    def _save(self, profile, post, submit=False):
        upload = self._read_upload()
        company_logo = self._read_company_logo()
        ein_value = post.get("ein")
        ein = profile.ein if not (ein_value or "").strip() and profile.ein else self._normalized_digits(
            ein_value, 9, _("EIN"), required=submit,
        )
        permit_number = self._normalized_digits(
            post.get("tax_permit_number"), 11, _("Número de permiso de Texas"), required=submit,
        )
        country = request.env.ref("base.us")
        state_id = int(post["state_id"]) if post.get("state_id") else False
        if state_id:
            state = request.env["res.country.state"].sudo().browse(state_id).exists()
            if not state or state.country_id != country:
                raise UserError(_("Seleccione un estado de USA."))
        phone_number = (post.get("phone") or "").strip()
        first_name = (post.get("first_name") or "").strip()
        last_name = (post.get("last_name") or "").strip()
        person_values = {
            "first_name": first_name, "last_name": last_name,
            "email": (post.get("email") or "").strip(),
            "join_community": bool(post.get("join_community")),
        }
        if first_name or last_name:
            person_values["name"] = " ".join(filter(None, [first_name, last_name]))
        company_values = {
            "street": (post.get("street") or "").strip(), "street2": (post.get("street2") or "").strip(),
            "city": (post.get("city") or "").strip(), "state_id": state_id,
            "zip": (post.get("zip") or "").strip(), "country_id": country.id,
            "phone": phone_number,
        }
        legal_business_name = (post.get("legal_business_name") or "").strip()
        old_state = profile.state
        person = self._person(profile, create=True)
        person.write(person_values)
        if legal_business_name and person == profile.partner_id:
            # The registered person becomes the contact of the customer company.
            person._dreyes_promote_to_company(legal_business_name)
        company = profile.partner_id.sudo()
        if company != person:
            if legal_business_name:
                company_values["name"] = legal_business_name
            if not company.email:
                company_values["email"] = person.email
        company.write(company_values)
        profile_values = {
            "legal_business_name": legal_business_name,
            "ein": ein, "tax_permit_number": permit_number,
        }
        if company_logo:
            profile_values["company_logo"] = company_logo
        profile.sudo().write(profile_values)
        if upload:
            attachment = request.env["ir.attachment"].sudo().create({
                "name": upload["filename"], "datas": base64.b64encode(upload["data"]),
                "mimetype": upload["mimetype"], "res_model": "dreyes.distributor.profile", "res_id": profile.id,
                "public": False,
            })
            permit = request.env["dreyes.distributor.permit"].sudo().create({
                "profile_id": profile.id, "attachment_id": attachment.id, "filename": upload["filename"],
                "mimetype": upload["mimetype"], "uploaded_by_id": request.env.user.id,
            })
            profile.sudo().current_permit_id = permit

        if submit:
            missing = profile._required_missing_labels()
            if missing:
                raise UserError(_("Faltan datos obligatorios: %s") % ", ".join(missing))
            profile.sudo().write({
                "state": "under_review", "submitted_at": fields.Datetime.now(),
                "submitted_by_id": request.env.user.id, "correction_reason": False,
                "reviewed_at": False, "reviewed_by_id": False, "approved_at": False, "approved_by_id": False,
            })
            profile.notify_reviewers(
                _("Perfil de distribuidor enviado a revisión"),
                _("El cliente %s envió su perfil de distribuidor a revisión.") % (profile.legal_business_name or profile.partner_id.name),
            )
        elif old_state == "pending_approval":
            profile.sudo().write({"state": "under_review", "reviewed_at": False, "reviewed_by_id": False})
            profile.notify_reviewers(_("Perfil modificado"), _("Un perfil pendiente de aprobación fue modificado y debe revisarse nuevamente."))
        elif old_state == "under_review":
            profile.notify_reviewers(_("Perfil modificado durante la revisión"), _("El cliente actualizó su expediente en revisión."))
        elif old_state == "approved" and upload:
            profile.sudo().write({"state": "under_review", "approved_at": False, "approved_by_id": False})
            profile.notify_reviewers(_("Nuevo tax permit"), _("Un cliente aprobado reemplazó su tax permit y requiere nueva revisión."))

    @http.route([PROFILE_URL, "/profile/complete"], type="http", auth="user", website=True, methods=["GET", "POST"])
    def distributor_profile(self, **post):
        if not request.website._dreyes_is_distribution_site():
            return request.redirect("/my/account")
        if not request.env.user._is_portal():
            return request.redirect("/my/home")
        profile = self._profile()
        if not profile:
            # The customer's company is linked to an internal user: it cannot hold a distributor profile.
            return request.render("dreyes_dist.portal_distributor_profile_unavailable")
        error = None
        if request.httprequest.method == "POST":
            try:
                action = post.get("action", "save")
                if action == "later":
                    return request.redirect("/my/home")
                self._save(profile, post, submit=action == "submit")
                return request.redirect(PROFILE_URL + "?saved=1")
            except (UserError, ValidationError, ValueError) as exc:
                error = exc.args[0] if exc.args else str(exc)
        values = self._values(profile, error=error)
        values["saved"] = request.params.get("saved")
        return request.render("dreyes_dist.portal_distributor_profile", values)

    @http.route("/my/distributor-profile/permit/<int:permit_id>", type="http", auth="user", website=True)
    def download_permit(self, permit_id, **kw):
        permit = request.env["dreyes.distributor.permit"].sudo().browse(permit_id).exists()
        profile = self._profile()
        if not permit or not profile or permit.profile_id != profile:
            return request.not_found()
        data = base64.b64decode(permit.attachment_id.datas or b"")
        return request.make_response(data, headers=[
            ("Content-Type", permit.mimetype or "application/octet-stream"),
            ("Content-Disposition", content_disposition(permit.filename)),
            ("X-Content-Type-Options", "nosniff"),
        ])


class DreyesDistributionPurchaseMixin:
    def _dreyes_blocked(self):
        return request.website._dreyes_is_distribution_site() and not request.website._dreyes_can_purchase()

    def _dreyes_blocked_redirect(self):
        if request.env.user._is_public():
            return request.redirect("/web/login?redirect=/shop")
        if request.website._dreyes_is_price_preview_user():
            return request.redirect("/shop")
        return request.redirect(PROFILE_URL)


class DreyesDistributionPricePreview(http.Controller):
    @http.route("/shop/dreyes_price_preview/<int:pricelist_id>", type="http", auth="user", website=True, sitemap=False)
    def price_preview(self, pricelist_id, **kw):
        """Let internal users preview the shop with the pricelist of a distribution segment."""
        website = request.website
        if not website._dreyes_is_price_preview_user():
            return request.not_found()
        if pricelist_id and pricelist_id not in website._dreyes_preview_segments().pricelist_id.ids:
            return request.not_found()
        request.session[PREVIEW_PRICELIST_SESSION_KEY] = pricelist_id or False
        request.session.pop(PRICELIST_SESSION_CACHE_KEY, None)
        return request.redirect(request.httprequest.referrer or "/shop")


class DreyesDistributionCart(DreyesDistributionPurchaseMixin, Cart):
    @http.route()
    def cart(self, id=None, access_token=None, revive_method="", **post):
        if self._dreyes_blocked():
            return self._dreyes_blocked_redirect()
        return super().cart(id=id, access_token=access_token, revive_method=revive_method, **post)

    @http.route()
    def add_to_cart(self, product_template_id, product_id, **kwargs):
        if self._dreyes_blocked():
            raise UserError(_("Su cuenta debe estar aprobada antes de comprar."))
        return super().add_to_cart(product_template_id, product_id, **kwargs)

    @http.route()
    def update_cart(self, line_id, quantity, product_id=None, **kwargs):
        if self._dreyes_blocked():
            raise UserError(_("Su cuenta debe estar aprobada antes de comprar."))
        return super().update_cart(line_id, quantity, product_id=product_id, **kwargs)


class DreyesDistributionWebsiteSale(DreyesDistributionPurchaseMixin, WebsiteSale):

    @http.route()
    def is_add_to_cart_allowed(self, product_id, **kwargs):
        if self._dreyes_blocked():
            return False
        return super().is_add_to_cart_allowed(product_id, **kwargs)

    @http.route()
    def shop_checkout(self, try_skip_step=None, **query_params):
        if self._dreyes_blocked():
            return self._dreyes_blocked_redirect()
        return super().shop_checkout(try_skip_step=try_skip_step, **query_params)

    @http.route()
    def shop_payment(self, **post):
        if self._dreyes_blocked():
            return self._dreyes_blocked_redirect()
        return super().shop_payment(**post)

    @http.route()
    def shop_payment_validate(self, sale_order_id=None, **post):
        if self._dreyes_blocked():
            return self._dreyes_blocked_redirect()
        return super().shop_payment_validate(sale_order_id=sale_order_id, **post)
