"""Signing in, signing up, and the three modes that bypass all of it.

Local mode, skip-auth and guest access each short-circuit this in a
different way, which is why they are gathered here rather than checked
in every route: the rules about who may do what are easier to audit when
they sit in one file.

Lifted out of main.py, which had grown past this project's 1,000-line
limit. Behaviour is unchanged; everything the routes used from main.py
is passed in rather than imported, so this module has no way to reach
back into the application it is mounted on.
"""

import os
import secrets

from flask import (Blueprint, jsonify, redirect, render_template, request,
                   session, url_for)

from src.auth_db import (authenticate_user, claim_first_admin, create_user,
                         create_verification_token, get_guest_crawls_last_24h,
                         get_or_create_zoho_user, get_user_by_email, get_user_settings,
                         save_user_settings, verify_token)
from src.email_service import is_email_configured
from src.zoho_oauth import ZohoOAuthError

# Per-user table view preferences (hidden columns in Overview/Internal/External)
UI_TABLES = ('overview', 'internal', 'external')


def sanitize_table_preferences(preferences):
    """Keep only known table names and string column keys."""
    clean = {}
    if not isinstance(preferences, dict):
        return clean
    for table in UI_TABLES:
        entry = preferences.get(table)
        if not isinstance(entry, dict):
            continue
        hidden = entry.get('hidden')
        if not isinstance(hidden, list):
            continue
        clean[table] = {
            'hidden': [str(key) for key in hidden if isinstance(key, str)]
        }
    return clean


def print_startup_notices(local_mode, skip_auth, zoho):
    """Startup banners for the two sign-in setups an operator must know about."""
    if not local_mode and not skip_auth and not is_email_configured():
        from src.auth_db import has_admin
        print("=" * 60)
        print("EMAIL NOT CONFIGURED (no SMTP_USER / SMTP_PASSWORD)")
        print("Accounts can't be verified by email.")
        if has_admin():
            print("New accounts need approval: python manage.py approve <username>")
        else:
            print("No admin account yet: the first account to register (or an")
            print("existing unverified account logging in) becomes the admin.")
        print("=" * 60)

    if zoho and zoho.enabled:
        print("=" * 60)
        print("ZOHO OAUTH LOGIN ENABLED")
        print(f"Accounts server: {zoho.accounts_url}")
        if zoho.allowed_domains:
            print(f"Allowed email domains: {', '.join(zoho.allowed_domains)}")
        print(f"New Zoho users: {'created with tier ' + repr(zoho.default_tier) if zoho.allow_signup else 'not allowed'}")
        print("=" * 60)


def create_blueprint(flags, helpers):
    """Build the blueprint.

    `flags` carries LOCAL_MODE, SKIP_AUTH, DISABLE_REGISTER,
    DISABLE_GUEST and ZOHO (src.zoho_oauth.ZohoOAuthConfig, or None).
    `helpers` carries the functions main.py owns:
    login_required, get_client_ip, auto_login_local_mode, skip_auth_login,
    send_verification_email and send_welcome_email.
    """
    api = Blueprint('auth_routes', __name__)

    LOCAL_MODE = flags['LOCAL_MODE']
    SKIP_AUTH = flags['SKIP_AUTH']
    DISABLE_REGISTER = flags['DISABLE_REGISTER']
    DISABLE_GUEST = flags['DISABLE_GUEST']
    ZOHO = flags.get('ZOHO')
    zoho_enabled = bool(ZOHO and ZOHO.enabled)
    login_required = helpers['login_required']
    get_client_ip = helpers['get_client_ip']
    auto_login_local_mode = helpers['auto_login_local_mode']
    skip_auth_login = helpers['skip_auth_login']
    send_verification_email = helpers['send_verification_email']
    send_welcome_email = helpers['send_welcome_email']

    @api.route('/login')
    def login_page():
        # In local mode, auto-login and redirect to index
        if LOCAL_MODE:
            auto_login_local_mode()
            return redirect(url_for('index'))
        # Redirect to app if already logged in
        if 'user_id' in session:
            return redirect(url_for('index'))
        return render_template('login.html', registration_disabled=DISABLE_REGISTER, guest_disabled=DISABLE_GUEST, skip_auth=SKIP_AUTH,
                               zoho_enabled=zoho_enabled, login_error=session.pop('login_error', None))

    def _zoho_redirect_uri():
        return ZOHO.redirect_uri or url_for('auth_routes.zoho_callback', _external=True)

    @api.route('/auth/zoho/login')
    def zoho_login():
        if not zoho_enabled:
            return redirect(url_for('auth_routes.login_page'))
        state = secrets.token_urlsafe(32)
        session['zoho_oauth_state'] = state
        return redirect(ZOHO.authorize_url(_zoho_redirect_uri(), state))

    @api.route('/auth/zoho/callback')
    def zoho_callback():
        if not zoho_enabled:
            return redirect(url_for('auth_routes.login_page'))

        def fail(message):
            session['login_error'] = message
            return redirect(url_for('auth_routes.login_page'))

        expected_state = session.pop('zoho_oauth_state', None)
        if request.args.get('error'):
            return fail('Zoho login was cancelled or denied.')
        if not expected_state or not secrets.compare_digest(expected_state, request.args.get('state', '')):
            return fail('Zoho login expired or was invalid. Please try again.')
        code = request.args.get('code')
        if not code:
            return fail('Zoho did not return an authorization code.')

        try:
            accounts_server = ZOHO.accounts_server_for(request.args.get('accounts-server'))
            identity = ZOHO.fetch_identity(code, _zoho_redirect_uri(), accounts_server)
        except ZohoOAuthError as e:
            print(f"Zoho OAuth error: {e}")
            return fail(str(e))

        if not ZOHO.domain_allowed(identity['email']):
            return fail('Your Zoho account\'s email domain is not allowed to log in here.')

        success, message, user_data = get_or_create_zoho_user(
            identity['zoho_id'], identity['email'], identity['name'],
            default_tier=ZOHO.default_tier, allow_create=ZOHO.allow_signup)
        if not success:
            return fail(message)

        session.clear()
        session['user_id'] = user_data['id']
        session['username'] = user_data['username']
        session['tier'] = user_data['tier']
        session.permanent = True
        return redirect(url_for('index'))

    @api.route('/register')
    def register_page():
        # Redirect to app if already logged in
        if 'user_id' in session:
            return redirect(url_for('index'))
        return render_template('register.html', registration_disabled=DISABLE_REGISTER)

    @api.route('/verify')
    def verify_email():
        """Email verification endpoint"""
        token = request.args.get('token')

        if not token:
            return render_template('verification_result.html',
                                 success=False,
                                 message='Invalid verification link',
                                 app_source='main')

        # Verify the token
        success, message, app_source, user_email = verify_token(token)

        # Send welcome email if successful
        if success and user_email:
            try:
                user = get_user_by_email(user_email)
                if user:
                    send_welcome_email(user_email, user['username'], app_source or 'main')
            except Exception as e:
                print(f"Error sending welcome email: {e}")

        # Determine redirect URL based on app_source
        redirect_url = None
        if success:
            if app_source == 'workshop':
                redirect_url = os.getenv('WORKSHOP_APP_URL', 'https://workshop.toadstone.com')
            else:
                redirect_url = url_for('login_page')

        return render_template('verification_result.html',
                             success=success,
                             message=message,
                             app_source=app_source or 'main',
                             redirect_url=redirect_url)

    @api.route('/api/register', methods=['POST'])
    def register():
        # Check if registration is disabled
        if DISABLE_REGISTER:
            return jsonify({'success': False, 'message': 'Registration is currently disabled'})

        data = request.get_json()
        username = data.get('username')
        email = data.get('email')
        password = data.get('password')

        success, message, user_id = create_user(username, email, password)

        # In local mode, auto-verify and set to admin tier
        if success and LOCAL_MODE:
            try:
                from src.auth_db import verify_user, set_user_tier
                # create_user returns the new id. This used to look it up
                # in "data/users.db" beside this file (src/api/data/), a
                # database that does not exist since the move out of
                # main.py, so local accounts were never auto-verified.
                if user_id:
                    verify_user(user_id)
                    set_user_tier(user_id, 'admin')
                    message = 'Account created and verified! You have admin access in local mode.'
            except Exception as e:
                print(f"Error during local mode auto-verification: {e}")
                # Don't fail the registration, just log the error
                # The account is still created successfully
        elif success and not is_email_configured():
            # No SMTP: nobody can verify by email. The first account on the
            # instance is its owner and becomes admin; anyone after that needs the
            # admin to approve them (python manage.py approve <username>).
            if claim_first_admin(user_id):
                print(f"Email is not configured: '{username}' is the first account and is now the admin of this instance")
                message = 'Account created! As the first account on this server, you are its admin. You can log in now.'
            else:
                message = ("Account created, but this server can't send verification emails, "
                           "so whoever runs it needs to approve your account before you can log in.")
        elif success:
            # Not in local mode - send verification email
            is_resend = (message == 'resend')
            try:
                # Create verification token
                token = create_verification_token(user_id, app_source='main')
                if token:
                    # Send verification email
                    email_success, email_message = send_verification_email(
                        email, username, token, app_source='main', is_resend=is_resend
                    )
                    if email_success:
                        if is_resend:
                            message = 'A verification email was already sent to this address. We\'ve updated your account details and sent a new verification link.'
                        else:
                            message = 'Registration successful! Please check your email to verify your account.'
                    else:
                        message = 'Account created, but we could not send the verification email. Please contact support.'
                        print(f"Email error: {email_message}")
                else:
                    message = 'Account created, but verification token generation failed. Please contact support.'
            except Exception as e:
                print(f"Error sending verification email: {e}")
                message = 'Account created, but we could not send the verification email. Please contact support.'

        return jsonify({'success': success, 'message': message})

    @api.route('/api/login', methods=['POST'])
    def login():
        data = request.get_json()
        username = (data.get('username') or '').strip()
        password = data.get('password') or ''

        # Dangerously skip auth: accept any username with no password.
        # Username is only used to separate per-user sessions.
        if SKIP_AUTH:
            if not username:
                return jsonify({'success': False, 'message': 'Username required'})
            if len(username) > 50:
                return jsonify({'success': False, 'message': 'Username must be 50 characters or less'})
            success, message = skip_auth_login(username)
            return jsonify({'success': success, 'message': message})

        success, message, user_data = authenticate_user(username, password,
                                                        email_configured=is_email_configured())

        if success:
            session['user_id'] = user_data['id']
            session['username'] = user_data['username']
            # In local mode, always give admin tier
            session['tier'] = 'admin' if LOCAL_MODE else user_data['tier']
            session.permanent = True  # Remember login

        return jsonify({'success': success, 'message': message})

    @api.route('/api/guest-login', methods=['POST'])
    def guest_login():
        """Login as a guest user (no account required, limited to 3 crawls/24h)"""
        if DISABLE_GUEST:
            return jsonify({'success': False, 'message': 'Guest login is disabled'})

        # Create a guest session with no user_id but with tier='guest'
        # In local mode, guests also get admin tier
        session['user_id'] = None
        session['username'] = 'Guest'
        session['tier'] = 'admin' if LOCAL_MODE else 'guest'
        session.permanent = False  # Don't persist guest sessions

        return jsonify({'success': True, 'message': 'Logged in as guest'})

    @api.route('/api/logout', methods=['POST'])
    @login_required
    def logout():
        session.clear()
        return jsonify({'success': True, 'message': 'Logged out successfully'})

    @api.route('/api/user/info')
    @login_required
    def user_info():
        """Get current user info including tier"""
        from src.auth_db import get_crawls_last_24h
        user_id = session.get('user_id')
        tier = session.get('tier', 'guest')
        username = session.get('username')

        # Get crawl count
        crawls_today = 0
        if tier == 'guest':
            # For guests, count from IP address
            client_ip = get_client_ip()
            crawls_today = get_guest_crawls_last_24h(client_ip)
        else:
            # For registered users, count from database
            crawls_today = get_crawls_last_24h(user_id)

        return jsonify({
            'success': True,
            'user': {
                'id': user_id,
                'username': username,
                'tier': tier,
                'crawls_today': crawls_today,
                'crawls_remaining': max(0, 3 - crawls_today) if tier == 'guest' else -1
            }
        })

    @api.route('/api/ui/preferences')
    @login_required
    def get_ui_preferences():
        """Return the current user's table column preferences."""
        user_id = session.get('user_id')
        if user_id:
            saved = get_user_settings(user_id) or {}
            preferences = saved.get('uiPreferences', {})
        else:
            preferences = session.get('uiPreferences', {})
        return jsonify({
            'success': True,
            'preferences': sanitize_table_preferences(preferences)
        })

    @api.route('/api/ui/preferences', methods=['POST'])
    @login_required
    def save_ui_preferences():
        """Persist the current user's table column preferences."""
        data = request.get_json(silent=True) or {}
        preferences = sanitize_table_preferences(data.get('preferences', data))

        user_id = session.get('user_id')
        if user_id:
            saved = get_user_settings(user_id) or {}
            saved['uiPreferences'] = preferences
            success, message = save_user_settings(user_id, saved)
            if not success:
                return jsonify({'success': False, 'error': message}), 500
        else:
            session['uiPreferences'] = preferences

        return jsonify({
            'success': True,
            'preferences': preferences
        })

    return api
