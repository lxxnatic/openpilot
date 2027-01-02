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
        int[] borderR = new int[Math.max(1, borderCap)];
        int[] borderG = new int[Math.max(1, borderCap)];
        int[] borderB = new int[Math.max(1, borderCap)];
        int bi = 0;
        for (int x = xStart; x <= xEnd; x++) {
            int idxTop = yStart * width + x;
            int pTop = pixels[idxTop];
            border[bi] = lum[idxTop];
            borderR[bi] = (pTop >> 16) & 0xFF;
            borderG[bi] = (pTop >> 8) & 0xFF;
            borderB[bi] = pTop & 0xFF;
            bi++;
            if (yEnd != yStart) {
                int idxBot = yEnd * width + x;
                int pBot = pixels[idxBot];
                border[bi] = lum[idxBot];
                borderR[bi] = (pBot >> 16) & 0xFF;
                borderG[bi] = (pBot >> 8) & 0xFF;
                borderB[bi] = pBot & 0xFF;
                bi++;
            }
        }
        for (int y = yStart + 1; y < yEnd; y++) {
            int idxLeft = y * width + xStart;
            int pLeft = pixels[idxLeft];
            border[bi] = lum[idxLeft];
            borderR[bi] = (pLeft >> 16) & 0xFF;
            borderG[bi] = (pLeft >> 8) & 0xFF;
            borderB[bi] = pLeft & 0xFF;
            bi++;
            if (xEnd != xStart) {
                int idxRight = y * width + xEnd;
                int pRight = pixels[idxRight];
                border[bi] = lum[idxRight];
                borderR[bi] = (pRight >> 16) & 0xFF;
                borderG[bi] = (pRight >> 8) & 0xFF;
                borderB[bi] = pRight & 0xFF;
                bi++;
            }
        }
        Arrays.sort(border, 0, bi);
        Arrays.sort(borderR, 0, bi);
        Arrays.sort(borderG, 0, bi);
        Arrays.sort(borderB, 0, bi);
        int bgLum = border[bi / 2];
        int bgR = borderR[bi / 2];
        int bgG = borderG[bi / 2];
        int bgB = borderB[bi / 2];

        Result pin = detectChromaticArrivalPin(pixels, width, height, bgR, bgG, bgB);
        if (pin != null) {
            return pin;
        }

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

    private static Result detectChromaticArrivalPin(int[] pixels, int width, int height,
                                                    int bgR, int bgG, int bgB) {
        int xMin = (width >= 16 && height >= 16) ? 1 : 0;
        int yMin = (width >= 16 && height >= 16) ? 1 : 0;
        int xMax = width - 1 - xMin;
        int yMax = height - 1 - yMin;

        // Pass 1: border-relative chromatic mask (works inside uniform TBT banners of any color).
        boolean[] chrom = new boolean[width * height];
        int x0 = width;
        int y0 = height;
        int x1 = -1;
        int y1 = -1;
        int chromCount = 0;

        for (int y = yMin; y <= yMax; y++) {
            int row = y * width;
            for (int x = xMin; x <= xMax; x++) {
                int p = pixels[row + x];
                int r = (p >> 16) & 0xFF;
                int g = (p >> 8) & 0xFF;
                int b = p & 0xFF;
                int colorDist = Math.abs(r - bgR) + Math.abs(g - bgG) + Math.abs(b - bgB);
                int maxC = Math.max(r, Math.max(g, b));
                int minC = Math.min(r, Math.min(g, b));
                int sat = maxC - minC;
                if (colorDist >= 95 && sat >= 55) {
                    chrom[row + x] = true;
                    chromCount++;
                    if (x < x0) x0 = x;
                    if (x > x1) x1 = x;
                    if (y < y0) y0 = y;
                    if (y > y1) y1 = y;
                }
            }
        }
        Result pass1 = matchChromaticTeardrop(chrom, chromCount, x0, y0, x1, y1, width);
        if (pass1 != null) {
            return pass1;
        }

        // Pass 2: border-independent vivid-pin mask when a crop spills past the banner onto dark bezel/map.
        Arrays.fill(chrom, false);
        x0 = width;
        y0 = height;
        x1 = -1;
        y1 = -1;
        chromCount = 0;
        for (int y = yMin; y <= yMax; y++) {
            int row = y * width;
            for (int x = xMin; x <= xMax; x++) {
                int p = pixels[row + x];
                int r = (p >> 16) & 0xFF;
                int g = (p >> 8) & 0xFF;
                int b = p & 0xFF;
                int maxC = Math.max(r, Math.max(g, b));
                int minC = Math.min(r, Math.min(g, b));
                int sat = maxC - minC;
                if (sat >= 115 && maxC >= 140) {
                    chrom[row + x] = true;
                    chromCount++;
                    if (x < x0) x0 = x;
                    if (x > x1) x1 = x;
                    if (y < y0) y0 = y;
                    if (y > y1) y1 = y;
                }
            }
        }
        return matchChromaticTeardrop(chrom, chromCount, x0, y0, x1, y1, width);
    }

    private static Result matchChromaticTeardrop(boolean[] chrom, int chromCount,
                                                 int x0, int y0, int x1, int y1, int width) {
        if (chromCount < 48 || x1 < x0 || y1 < y0) {
            return null;
        }
        int pw = x1 - x0 + 1;
        int ph = y1 - y0 + 1;
        if (pw < 12 || ph < 14) {
            return null;
        }
        double aspect = pw / (double) ph;
        if (aspect < 0.52 || aspect > 1.08) {
            return null;
        }

        int[] rowL = new int[ph];
        int[] rowR = new int[ph];
        Arrays.fill(rowL, -1);
        Arrays.fill(rowR, -1);
        int silArea = 0;
        int symInter = 0;
        int symUnion = 0;

        for (int ry = 0; ry < ph; ry++) {
            int row = (y0 + ry) * width;
            int l = -1;
            int r = -1;
            for (int rx = 0; rx < pw; rx++) {
                if (chrom[row + x0 + rx]) {
                    if (l < 0) l = rx;
                    r = rx;
                }
            }
            if (l < 0) {
                continue;
            }
            rowL[ry] = l;
            rowR[ry] = r;
            silArea += (r - l + 1);

            int ml = pw - 1 - r;
            int mr = pw - 1 - l;
            int inter = Math.max(0, Math.min(r, mr) - Math.max(l, ml) + 1);
            int union = (r - l + 1) + (mr - ml + 1) - inter;
            symInter += inter;
            symUnion += union;
        }

        if (silArea <= 0 || symUnion <= 0) {
            return null;
        }
        double chromRatio = chromCount / (double) silArea;
        if (chromRatio < 0.30) {
            return null;
        }
        double silFill = silArea / (double) (pw * ph);
        if (silFill < 0.45 || silFill > 0.86) {
            return null;
        }
        double silSym = symInter / (double) symUnion;
        if (silSym < 0.72) {
            return null;
        }

        double[] bw = new double[5];
        double[] bcx = new double[5];
        double denX = Math.max(1.0, pw - 1.0);
        for (int b = 0; b < 5; b++) {
            int ry0 = b * ph / 5;
            int ry1 = Math.max(ry0 + 1, (b + 1) * ph / 5);
            double wSum = 0.0;
            double cxSum = 0.0;
            int cnt = 0;
            for (int ry = ry0; ry < ry1 && ry < ph; ry++) {
                if (rowL[ry] < 0) {
                    continue;
                }
                wSum += (rowR[ry] - rowL[ry] + 1) / (double) pw;
                cxSum += ((rowL[ry] + rowR[ry]) * 0.5) / denX;
                cnt++;
            }
            if (cnt == 0) {
                return null;
            }
            bw[b] = wSum / cnt;
            bcx[b] = cxSum / cnt;
            if (bcx[b] < 0.36 || bcx[b] > 0.64) {
                return null;
            }
        }

        if (bw[0] >= 0.35 && bw[1] >= 0.78 && bw[2] >= 0.68
                && bw[3] < bw[1] * 0.88
                && bw[4] <= 0.48 && bw[4] < bw[3] * 0.85 && bw[4] < bw[0] * 0.88) {
            return new Result(201, String.format(Locale.US,
                    "arrive_pin asp=%.2f fill=%.2f chr=%.2f sym=%.2f w=%.2f,%.2f,%.2f,%.2f,%.2f",
                    aspect, silFill, chromRatio, silSym, bw[0], bw[1], bw[2], bw[3], bw[4]));
        }
        return null;
    }

    private static Result detectMonoArrivalPin(boolean[] mask, int width, int x0, int y0, int mw, int mh,
                                               double fill, double symIou, double botMid, String info) {
        double aspect = mw / (double) mh;
        if (aspect < 0.54 || aspect > 1.02 || fill < 0.46 || fill > 0.84 || symIou < 0.74 || botMid < 0.22) {
            return null;
        }
        int[] rowL = new int[mh];
        int[] rowR = new int[mh];
        int[] rowFg = new int[mh];
        Arrays.fill(rowL, -1);
        Arrays.fill(rowR, -1);
        for (int ry = 0; ry < mh; ry++) {
            int row = (y0 + ry) * width + x0;
            int l = -1;
            int r = -1;
            int fg = 0;
            for (int rx = 0; rx < mw; rx++) {
                if (mask[row + rx]) {
                    if (l < 0) l = rx;
                    r = rx;
                    fg++;
                }
            }
            rowL[ry] = l;
            rowR[ry] = r;
            rowFg[ry] = fg;
        }
        double[] bw = new double[5];
        double[] bcx = new double[5];
        double denX = Math.max(1.0, mw - 1.0);
        int b3Fg = 0;
        int b3Span = 0;
        for (int b = 0; b < 5; b++) {
            int ry0 = b * mh / 5;
            int ry1 = Math.max(ry0 + 1, (b + 1) * mh / 5);
            double wSum = 0.0;
            double cxSum = 0.0;
            int cnt = 0;
            for (int ry = ry0; ry < ry1 && ry < mh; ry++) {
                if (rowL[ry] < 0) {
                    continue;
                }
                int span = rowR[ry] - rowL[ry] + 1;
                wSum += span / (double) mw;
                cxSum += ((rowL[ry] + rowR[ry]) * 0.5) / denX;
                cnt++;
                if (b == 3) {
                    b3Fg += rowFg[ry];
                    b3Span += span;
                }
            }
            if (cnt == 0) {
                return null;
            }
            bw[b] = wSum / cnt;
            bcx[b] = cxSum / cnt;
            if (bcx[b] < 0.36 || bcx[b] > 0.64) {
                return null;
            }
        }
        if (b3Span <= 0 || (b3Fg / (double) b3Span) < 0.55) {
            return null;
        }
        if (bw[0] >= 0.40 && bw[1] >= 0.80 && bw[2] >= 0.70
                && bw[3] < bw[1] * 0.88
                && bw[4] <= 0.46 && bw[4] < bw[3] * 0.78 && bw[4] < bw[0] * 0.85) {
            return new Result(201, "arrive_pin_mono " + info);
        }
        return null;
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
        double aspect = mw / (double) mh;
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
                "asp=%.2f sym=%.2f bx=%.2f tx=%.2f bl=%.2f bm=%.2f br=%.2f hole=%.2f tl=%.2f tr=%.2f",
                aspect, symIou, botX, topX, botLeft, botMid, botRight, centerHole, tlCorner, trCorner);

        // 0. Monochrome arrival teardrop pin (solid lower taper, distinct from hollow roundabout ring).
        Result monoPin = detectMonoArrivalPin(mask, width, x0, y0, mw, mh, fill, symIou, botMid, info);
        if (monoPin != null) {
            return monoPin;
        }

        // 1. U-turn: two legs at bottom, gap in bottom-center, full top arch, compact aspect and hollow interior.
        if (aspect <= 1.30 && centerHole <= 0.24
                && botLeft >= 0.22 && botRight >= 0.22 && botMid < Math.min(botLeft, botRight) * 0.65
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
            if (aspect <= 1.40 && g[0][2] > g[0][0] + 0.15) {
                return new Result(16, "sharp_left2 " + info);
            }
            if (aspect <= 1.40 && g[0][0] > g[0][2] + 0.15) {
                return new Result(19, "sharp_right2 " + info);
            }
            if (aspect <= 1.30 && centerHole <= 0.24
                    && botMid < Math.min(botLeft, botRight) * 0.70 && g[0][1] >= 0.20) {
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
