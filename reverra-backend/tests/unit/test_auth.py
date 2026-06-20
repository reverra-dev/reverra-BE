"""
tests/unit/test_auth.py
────────────────────────
Unit tests for auth security functions.

These tests run without any database or Redis connection.
They test the pure logic of JWT creation and verification.

Run with:
    pytest tests/unit/test_auth.py -v
"""

import pytest
import time
from jose import JWTError

from app.core.security import (
    hash_password,
    verify_password,
    create_access_token,
    create_refresh_token,
    decode_access_token,
    decode_refresh_token,
)


# ── Password hashing ───────────────────────────────────────────

class TestPasswordHashing:
    def test_hash_is_not_plaintext(self):
        """Hashed password should never equal the original."""
        password = "MyPassword123"
        hashed = hash_password(password)
        assert hashed != password

    def test_verify_correct_password(self):
        """Correct password should verify successfully."""
        password = "MyPassword123"
        hashed = hash_password(password)
        assert verify_password(password, hashed) is True

    def test_verify_wrong_password(self):
        """Wrong password should fail verification."""
        hashed = hash_password("MyPassword123")
        assert verify_password("WrongPassword123", hashed) is False

    def test_same_password_different_hashes(self):
        """
        bcrypt generates different hashes for the same password.
        This is normal — bcrypt uses a random salt.
        Both should still verify correctly.
        """
        password = "MyPassword123"
        hash1 = hash_password(password)
        hash2 = hash_password(password)
        assert hash1 != hash2
        assert verify_password(password, hash1) is True
        assert verify_password(password, hash2) is True


# ── JWT tokens ─────────────────────────────────────────────────

class TestJWTTokens:
    def setup_method(self):
        """Set up test data before each test."""
        self.user_data = {
            "sub": "550e8400-e29b-41d4-a716-446655440000",
            "business_id": "660e8400-e29b-41d4-a716-446655440000",
            "role": "admin",
        }

    def test_create_access_token_returns_string(self):
        """Access token should be a non-empty string."""
        token = create_access_token(self.user_data)
        assert isinstance(token, str)
        assert len(token) > 0

    def test_decode_access_token_returns_correct_data(self):
        """Decoded token should contain all original data."""
        token = create_access_token(self.user_data)
        payload = decode_access_token(token)

        assert payload["sub"] == self.user_data["sub"]
        assert payload["business_id"] == self.user_data["business_id"]
        assert payload["role"] == self.user_data["role"]
        assert payload["type"] == "access"

    def test_refresh_token_type_is_refresh(self):
        """Refresh token should have type='refresh'."""
        token = create_refresh_token(self.user_data)
        payload = decode_refresh_token(token)
        assert payload["type"] == "refresh"

    def test_access_token_rejected_as_refresh(self):
        """Access token should be rejected when decoded as refresh token."""
        access_token = create_access_token(self.user_data)
        with pytest.raises(JWTError):
            decode_refresh_token(access_token)

    def test_refresh_token_rejected_as_access(self):
        """Refresh token should be rejected when decoded as access token."""
        refresh_token = create_refresh_token(self.user_data)
        with pytest.raises(JWTError):
            decode_access_token(refresh_token)

    def test_tampered_token_is_rejected(self):
        """Modifying token content should fail signature verification."""
        token = create_access_token(self.user_data)
        # Tamper with the token by changing a character in the payload
        parts = token.split(".")
        parts[1] = parts[1][:-1] + ("A" if parts[1][-1] != "A" else "B")
        tampered_token = ".".join(parts)

        with pytest.raises(JWTError):
            decode_access_token(tampered_token)

    def test_completely_fake_token_rejected(self):
        """A made-up token string should be rejected."""
        with pytest.raises(JWTError):
            decode_access_token("this.is.fake")

    def test_empty_token_rejected(self):
        """Empty string should be rejected."""
        with pytest.raises(JWTError):
            decode_access_token("")
