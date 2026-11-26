package com.namastebuddha.app;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import com.namastebuddha.app.core.ReplayEngine;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicLong;

/** User-initiated/app-use scheduled replay only. No boot receiver, autostart, foreground notification, or alternate origin. */
public final class ReplayJobService extends JobService {
    private static final String TAG = "NamasteNativeReplay";
    private static final int JOB_ID = 3401;
    private static final int IMMEDIATE_JOB_ID = 3402;
    private static final long MIN_INTERVAL_MS = 15L * 60L * 1000L;
    private static final int BACKOFF_MS = 30 * 1000;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final AtomicLong jobGeneration = new AtomicLong();
    private ExecutorService executor;
    private long activeGeneration;

    public static void schedule(Context context) {
        if (context == null) return;
        Context app = context.getApplicationContext();
        JobInfo info = new JobInfo.Builder(JOB_ID, new ComponentName(app, ReplayJobService.class))
                .setPeriodic(MIN_INTERVAL_MS)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setRequiresBatteryNotLow(true)
                .setBackoffCriteria(JobInfo.BACKOFF_POLICY_EXPONENTIAL, BACKOFF_MS)
                .build();
        int result = app.getSystemService(JobScheduler.class).schedule(info);
        if (result != JobScheduler.RESULT_SUCCESS) Log.w(TAG, "Native replay job could not be scheduled");
    }

    public static void scheduleImmediate(Context context) {
        if (context == null) return;
        Context app = context.getApplicationContext();
        JobInfo info = new JobInfo.Builder(IMMEDIATE_JOB_ID, new ComponentName(app, ReplayJobService.class))
                .setMinimumLatency(0L)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setRequiresBatteryNotLow(true)
                .setBackoffCriteria(JobInfo.BACKOFF_POLICY_EXPONENTIAL, BACKOFF_MS)
                .build();
        int result = app.getSystemService(JobScheduler.class).schedule(info);
        if (result != JobScheduler.RESULT_SUCCESS) Log.w(TAG, "Immediate native replay job could not be scheduled");
    }

    public static void cancel(Context context) {
        if (context == null) return;
        JobScheduler scheduler = context.getApplicationContext().getSystemService(JobScheduler.class);
        scheduler.cancel(JOB_ID);
        scheduler.cancel(IMMEDIATE_JOB_ID);
    }

    @Override public synchronized boolean onStartJob(final JobParameters params) {
        if (executor != null) {
            jobFinished(params, false);
            return false;
        }
        final long generation = jobGeneration.incrementAndGet();
        final ExecutorService running = Executors.newSingleThreadExecutor();
        executor = running;
        activeGeneration = generation;
        running.execute(new Runnable() {
            @Override public void run() {
                ReplayEngine.ReplayReport report;
                try {
                    report = NativeErp.get(getApplicationContext()).replay();
                } catch (Exception unavailable) {
                    report = new ReplayEngine.ReplayReport(0, 0, 0, 0, ReplayEngine.StopReason.QUEUE_FAILURE);
                }
                Log.i(TAG, report.toString());
                final boolean retry = params.getJobId() == IMMEDIATE_JOB_ID
                        && (report.reason() == ReplayEngine.StopReason.RETRY_WAIT
                        || report.reason() == ReplayEngine.StopReason.QUEUE_FAILURE);
                mainHandler.post(new Runnable() {
                    @Override public void run() { finishJob(params, generation, running, retry); }
                });
            }
        });
        return true;
    }

    private synchronized void finishJob(JobParameters params, long generation, ExecutorService running, boolean retry) {
        if (activeGeneration != generation || executor != running) return;
        executor = null;
        activeGeneration = 0L;
        running.shutdown();
        jobFinished(params, retry);
    }

    @Override public synchronized boolean onStopJob(JobParameters params) {
        jobGeneration.incrementAndGet();
        ExecutorService running = executor;
        executor = null;
        activeGeneration = 0L;
        if (running != null) running.shutdownNow();
        return false;
    }

    @Override public synchronized void onDestroy() {
        jobGeneration.incrementAndGet();
        ExecutorService running = executor;
        executor = null;
        activeGeneration = 0L;
        if (running != null) running.shutdownNow();
        super.onDestroy();
    }
}
