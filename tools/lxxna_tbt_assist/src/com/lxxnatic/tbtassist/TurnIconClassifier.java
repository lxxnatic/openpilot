package com.lxxnatic.tbtassist;

import java.util.Arrays;
import java.util.Locale;

/**
 * Pure Java geometric classifier for turn maneuver arrow icons cropped from Naver Map / TMAP screenshots.
 * Zero Android dependencies so it runs identically in JVM unit tests and on-device.
 */
public final class TurnIconClassifier {
    private TurnIconClassifier() {}

    public static final class Result {
        public final int turnType;
        public final String debug;

        public Result(int turnType, String debug) {
            this.turnType = turnType;
            this.debug = debug == null ? "" : debug;
        }
    }

    public static Result classifyArgb(int[] pixels, int width, int height) {
        if (pixels == null || width < 12 || height < 12 || pixels.length < width * height) {
            return new Result(-1, "invalid_input");
        }
        int total = width * height;
        int[] lum = new int[total];
        for (int i = 0; i < total; i++) {
            int p = pixels[i];
            int r = (p >> 16) & 0xFF;
            int g = (p >> 8) & 0xFF;
            int b = p & 0xFF;
            lum[i] = (299 * r + 587 * g + 114 * b) / 1000;
        }

        int inset = (width >= 20 && height >= 20) ? 1 : 0;
        int xStart = inset;
        int xEnd = width - 1 - inset;
        int yStart = inset;
        int yEnd = height - 1 - inset;

        int borderCap = 2 * (xEnd - xStart + 1) + 2 * Math.max(0, yEnd - yStart - 1);
        int[] border = new int[Math.max(1, borderCap)];
        int bi = 0;
        for (int x = xStart; x <= xEnd; x++) {
            border[bi++] = lum[yStart * width + x];
            if (yEnd != yStart) {
                border[bi++] = lum[yEnd * width + x];
            }
        }
        for (int y = yStart + 1; y < yEnd; y++) {
            border[bi++] = lum[y * width + xStart];
            if (xEnd != xStart) {
                border[bi++] = lum[y * width + xEnd];
            }
        }
        Arrays.sort(border, 0, bi);
        int bgLum = border[bi / 2];

        int minLum = 255;
        int maxLum = 0;
        for (int y = 1; y < height - 1; y++) {
            int row = y * width;
            for (int x = 1; x < width - 1; x++) {
                int v = lum[row + x];
                if (v < minLum) {
                    minLum = v;
                }
                if (v > maxLum) {
                    maxLum = v;
                }
            }
        }

        boolean[] mask = new boolean[total];
        int brightContrast = maxLum - bgLum;
        int darkContrast = bgLum - minLum;
        if (brightContrast >= 60 && brightContrast >= darkContrast) {
            double thresh = bgLum + brightContrast * 0.62;
            for (int i = 0; i < total; i++) {
                mask[i] = lum[i] >= thresh;
            }
        } else if (darkContrast >= 60) {
            double thresh = bgLum - darkContrast * 0.62;
            for (int i = 0; i < total; i++) {
                mask[i] = lum[i] <= thresh;
            }
        } else {
            return new Result(-1, "low_contrast(bg=" + bgLum + ",min=" + minLum + ",max=" + maxLum + ")");
        }

        return classifyMask(mask, width, height);
    }

    public static Result classifyMask(boolean[] mask, int width, int height) {
        if (mask == null || width < 10 || height < 12 || mask.length < width * height) {
            return new Result(-1, "invalid_mask");
        }
        int x0 = width;
        int y0 = height;
        int x1 = -1;
        int y1 = -1;
        int fgCount = 0;
        for (int y = 0; y < height; y++) {
            int row = y * width;
            for (int x = 0; x < width; x++) {
                if (mask[row + x]) {
                    fgCount++;
                    if (x < x0) x0 = x;
                    if (x > x1) x1 = x;
                    if (y < y0) y0 = y;
                    if (y > y1) y1 = y;
                }
            }
        }
        if (fgCount < 16) {
            return new Result(-1, "too_few");
        }
        int mw = x1 - x0 + 1;
        int mh = y1 - y0 + 1;
        if (mh < 12 || mw < 10) {
            return new Result(-1, "too_small(" + mw + "x" + mh + ")");
        }
        double fill = fgCount / (double) (mw * mh);
        if (fill < 0.08 || fill > 0.78) {
            return new Result(-1, String.format(Locale.US, "bad_fill:%.2f", fill));
        }

        double[][] g = new double[3][3];
        for (int r = 0; r < 3; r++) {
            int r0 = r * mh / 3;
            int r1 = Math.max(r0 + 1, (r + 1) * mh / 3);
            for (int c = 0; c < 3; c++) {
                int c0 = c * mw / 3;
                int c1 = Math.max(c0 + 1, (c + 1) * mw / 3);
                int cnt = 0;
                int area = (r1 - r0) * (c1 - c0);
                for (int y = r0; y < r1; y++) {
                    int row = (y0 + y) * width + x0;
                    for (int x = c0; x < c1; x++) {
                        if (mask[row + x]) {
                            cnt++;
                        }
                    }
                }
                g[r][c] = cnt / (double) Math.max(1, area);
            }
        }

        double denY = Math.max(1.0, mh - 1.0);
        double denX = Math.max(1.0, mw - 1.0);
        double botXSum = 0.0;
        int botCnt = 0;
        double topXSum = 0.0;
        int topCnt = 0;
        double leftYSum = 0.0;
        int leftCnt = 0;
        double rightYSum = 0.0;
        int rightCnt = 0;

        int symInter = 0;
        int symUnion = 0;

        for (int y = 0; y < mh; y++) {
            int row = (y0 + y) * width + x0;
            double ny = y / denY;
            for (int x = 0; x < mw; x++) {
                boolean v = mask[row + x];
                boolean mirror = mask[row + (mw - 1 - x)];
                if (v && mirror) {
                    symInter++;
                }
                if (v || mirror) {
                    symUnion++;
                }
                if (!v) {
                    continue;
                }
                double nx = x / denX;
                if (ny >= 0.75) {
                    botXSum += nx;
                    botCnt++;
                }
                if (ny <= 0.35) {
                    topXSum += nx;
                    topCnt++;
                }
                if (nx <= 0.30) {
                    leftYSum += ny;
                    leftCnt++;
                }
                if (nx >= 0.70) {
                    rightYSum += ny;
                    rightCnt++;
                }
            }
        }

        double botX = botCnt > 0 ? botXSum / botCnt : 0.5;
        double topX = topCnt > 0 ? topXSum / topCnt : 0.5;
        double symIou = symInter / (double) Math.max(1, symUnion);
        double leftCy = leftCnt > 0 ? leftYSum / leftCnt : 0.5;
        double rightCy = rightCnt > 0 ? rightYSum / rightCnt : 0.5;

        double botLeft = regionFill(mask, width, x0, y0, mw, mh, 0.00, 0.40, 0.65, 1.00);
        double botMid = regionFill(mask, width, x0, y0, mw, mh, 0.40, 0.60, 0.65, 1.00);
        double botRight = regionFill(mask, width, x0, y0, mw, mh, 0.60, 1.00, 0.65, 1.00);
        double centerHole = regionFill(mask, width, x0, y0, mw, mh, 0.35, 0.65, 0.35, 0.65);
        double tlCorner = regionFill(mask, width, x0, y0, mw, mh, 0.00, 0.30, 0.00, 0.25);
        double trCorner = regionFill(mask, width, x0, y0, mw, mh, 0.70, 1.00, 0.00, 0.25);

        String info = String.format(Locale.US,
                "sym=%.2f bx=%.2f tx=%.2f bl=%.2f bm=%.2f br=%.2f hole=%.2f tl=%.2f tr=%.2f",
                symIou, botX, topX, botLeft, botMid, botRight, centerHole, tlCorner, trCorner);

        // 1. U-turn: two legs at bottom, gap in bottom-center, full top arch.
        if (botLeft >= 0.22 && botRight >= 0.22 && botMid < Math.min(botLeft, botRight) * 0.65
                && g[0][1] >= 0.20 && g[0][0] >= 0.20 && g[0][2] >= 0.20) {
            return new Result(14, "uturn " + info);
        }

        // 2. Roundabout: hollow center, stem in bottom-mid, ring around middle.
        if (centerHole < 0.10 && botMid >= 0.20 && g[1][0] >= 0.18 && g[1][2] >= 0.18 && g[0][1] >= 0.15) {
            return new Result(131, "roundabout " + info);
        }

        // 3. Straight: strongly symmetric left-right, bottom stem & top centered.
        if (symIou >= 0.70 && botX >= 0.38 && botX <= 0.62 && topX >= 0.38 && topX <= 0.62 && botMid >= 0.25) {
            return new Result(51, "straight " + info);
        }

        // 4. Left-pointing turns.
        if (botX >= 0.55 && (botX - topX) >= 0.12 && g[2][2] > g[2][0] + 0.08) {
            if (leftCy >= 0.55 && botLeft >= 0.10) {
                return new Result(16, "sharp_left " + info);
            }
            if (tlCorner >= 0.45 && trCorner <= 0.05 && topX <= 0.38) {
                return new Result(7, "slight_left " + info);
            }
            return new Result(12, "left " + info);
        }

        // 5. Right-pointing turns.
        if (botX <= 0.45 && (topX - botX) >= 0.12 && g[2][0] > g[2][2] + 0.08) {
            if (rightCy >= 0.55 && botRight >= 0.10) {
                return new Result(19, "sharp_right " + info);
            }
            if (trCorner >= 0.45 && tlCorner <= 0.05 && topX >= 0.62) {
                return new Result(6, "slight_right " + info);
            }
            return new Result(13, "right " + info);
        }

        // 6. Sharp left/right or U-turn fallback when wide arrowhead shifts botX toward middle.
        if (botLeft >= 0.22 && botRight >= 0.22) {
            if (g[0][2] > g[0][0] + 0.15) {
                return new Result(16, "sharp_left2 " + info);
            }
            if (g[0][0] > g[0][2] + 0.15) {
                return new Result(19, "sharp_right2 " + info);
            }
            if (g[0][1] >= 0.20) {
                return new Result(14, "uturn2 " + info);
            }
        }

        // 7. Fork / slight turn with centered bottom stem.
        if (botX >= 0.32 && botX <= 0.68) {
            if (topX < botX - 0.10 && g[0][0] > g[0][2] + 0.12) {
                return new Result(7, "fork_left " + info);
            }
            if (topX > botX + 0.10 && g[0][2] > g[0][0] + 0.12) {
                return new Result(6, "fork_right " + info);
            }
        }

        return new Result(-1, "unknown " + info);
    }

    private static double regionFill(boolean[] mask, int width, int x0, int y0, int mw, int mh,
                                     double fx0, double fx1, double fy0, double fy1) {
        int rx0 = (int) (mw * fx0);
        int rx1 = Math.max(rx0 + 1, (int) (mw * fx1));
        int ry0 = (int) (mh * fy0);
        int ry1 = Math.max(ry0 + 1, (int) (mh * fy1));
        rx1 = Math.min(mw, rx1);
        ry1 = Math.min(mh, ry1);
        int cnt = 0;
        int area = Math.max(1, (rx1 - rx0) * (ry1 - ry0));
        for (int y = ry0; y < ry1; y++) {
            int row = (y0 + y) * width + x0;
            for (int x = rx0; x < rx1; x++) {
                if (mask[row + x]) {
                    cnt++;
                }
            }
        }
        return cnt / (double) area;
    }
}
