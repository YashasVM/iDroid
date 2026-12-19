// SPDX-License-Identifier: GPL-3.0-or-later
package dev.idroid.panel;

import java.io.File;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;

/** Short boot helpers can finish well inside Android's 100 ms timed Process.waitFor poll. */
final class BootWait {
    private BootWait() {}

    static boolean exited(Process p, int seconds) throws InterruptedException {
        return await(p, seconds, null);
    }

    static boolean terminate(Process p) throws InterruptedException {
        if (!p.isAlive()) return true;
        try {
            p.destroy();
            if (exited(p, 3)) return true;
            p.destroyForcibly();
            return exited(p, 3);
        } catch (InterruptedException e) {
            p.destroyForcibly();
            throw e;
        }
    }

    /** Follow just this attempt's appended output, even past a noisy driver preamble.
     * Retain enough overlap to find a readiness line split across writes or reads. */
    static final class LogLine implements BooleanSupplier {
        private final File log;
        private final byte[] needle;
        private final byte[] block = new byte[8192];
        private long at, seen;

        LogLine(File log, long from, String line) {
            this.log = log;
            at = seen = from;
            needle = line.getBytes(StandardCharsets.US_ASCII);
            if (needle.length == 0 || needle.length > block.length) throw new IllegalArgumentException();
        }

        @Override public boolean getAsBoolean() {
            long end = log.length();
            if (end <= seen) return false;
            // Bound one poll so even an endlessly growing log respects the timeout.
            end = Math.min(end, seen + (256 << 10));
            try (RandomAccessFile reader = new RandomAccessFile(log, "r")) {
                while (seen < end) {
                    reader.seek(at);
                    int n = (int) Math.min(end - at, block.length);
                    reader.readFully(block, 0, n);
                    outer: for (int i = 0; i <= n - needle.length; ++i) {
                        for (int k = 0; k < needle.length; ++k)
                            if (block[i + k] != needle[k]) continue outer;
                        return true;
                    }
                    seen = at + n;
                    at += Math.max(0, n - needle.length + 1);
                }
            } catch (IOException ignored) { }  // retry when the log becomes readable
            return false;
        }
    }

    // For fwprep, wait for exit. For gpu-host, wait for its own readiness line while
    // it is still alive. Back off to the old polling interval for slow starts.
    static boolean await(Process p, int seconds, BooleanSupplier ready) throws InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(seconds);
        long step = TimeUnit.MILLISECONDS.toNanos(8);
        for (;;) {
            if (ready != null && ready.getAsBoolean()) return p.isAlive();
            long left = deadline - System.nanoTime();
            if (left <= 0) return ready == null && !p.isAlive();
            if (p.waitFor(Math.min(left, step), TimeUnit.NANOSECONDS)) return ready == null;
            step = Math.min(step * 2, TimeUnit.MILLISECONDS.toNanos(100));
        }
    }

    /** Exponential reconnect delay (10 ms doubling up to maxMs) so host links attach quickly at boot. */
    static long retryDelayMs(int attempt, long maxMs) {
        if (maxMs <= 0) return 0;
        int shift = Math.max(0, Math.min(attempt, 10));
        return Math.min(10L << shift, maxMs);
    }

    /** Waits until {@code worker} exits, retrying across interrupts and restoring the interrupt flag afterwards. */
    static void joinUninterruptibly(Thread worker) {
        boolean interrupted = false;
        while (true) {
            try {
                worker.join();
                break;
            } catch (InterruptedException e) {
                interrupted = true;
            }
        }
        if (interrupted) Thread.currentThread().interrupt();
    }
}
