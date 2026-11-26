package com.namastebuddha.app.core;

/** Supplies the currently confirmed identity; null means no authenticated origin is available. */
public interface CredentialSupplier {
    NativeIdentity current();
}
