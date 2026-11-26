package com.namastebuddha.app.core;

import java.io.IOException;

/** Minimal ERP transport seam; implementations must not follow redirects or log credentials/bodies. */
public interface HttpClient {
    NativeResult execute(ServerBase base, NativeRequest request, String bearerToken) throws IOException;

    final class ResponseTooLargeException extends IOException {
        private static final long serialVersionUID = 1L;
        public ResponseTooLargeException() { super("ERP response exceeded the configured byte limit"); }
    }
}
