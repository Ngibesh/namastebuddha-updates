package com.namastebuddha.app.core;

public final class SystemClock implements Clock {
    @Override public long now() { return System.currentTimeMillis(); }
}
