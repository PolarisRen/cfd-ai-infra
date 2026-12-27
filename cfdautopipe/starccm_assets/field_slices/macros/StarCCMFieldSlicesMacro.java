import java.io.File;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Vector;

import star.base.neo.DoubleVector;
import star.base.neo.NamedObject;
import star.common.*;
import star.vis.*;

/**
 * CFDAutoPipe STAR-CCM+ 2306 field-slice final-export macro (read-only).
 *
 * Opens an EXISTING solved .sim, creates plane sections in memory only
 * (never saved back to the .sim), extracts real solution samples on those
 * planes with XyzInternalTable and exports one CSV per plane.  It does NOT
 * run the mesher, does NOT start/continue the solver and never calls
 * saveState().  If the .sim has no solution, extraction fails and the
 * manifest records the failure; nothing is fabricated.
 *
 * Inputs (environment variables set by cfdautopipe.starccm_field_slices):
 *   CFDAUTOPIPE_SLICE_SIM      absolute path of the existing .sim (required)
 *   CFDAUTOPIPE_SLICE_OUT      output directory for CSVs + manifest (required)
 *   CFDAUTOPIPE_SLICE_PLANES   optional comma list "id:axis:position"
 *                              axis in x|y|z, position "center" or metres.
 *                              default: x_mid:x:center,y_mid:y:center,z_mid:z:center
 *   CFDAUTOPIPE_SLICE_CENTER   optional "x,y,z" centre override (metres)
 *   CFDAUTOPIPE_SLICE_DIMENSION optional "3d"|"2d" (recorded only)
 *
 * Outputs: <out>/<id>.csv for every extracted plane and
 * <out>/macro_field_slices.json (schema starccm.field_slices.export.v1).
 */
public class StarCCMFieldSlicesMacro extends StarMacro {

    private static final String SCHEMA = "starccm.field_slices.export.v1";
    private static final String DEFAULT_PLANES = "x_mid:x:center,y_mid:y:center,z_mid:z:center";
    private static final String[] AXES = new String[]{"x", "y", "z"};

    private static void log(String s) {
        System.out.println("CFDAUTOPIPE_FIELD_SLICES " + s);
        System.out.flush();
    }

    private static String safe(Object o) {
        return o == null ? "" : String.valueOf(o);
    }

    private static String env(String key, String def) {
        String v = System.getenv(key);
        return (v == null || v.trim().isEmpty()) ? def : v.trim();
    }

    private static String jsonStr(Object value) {
        if (value == null) return "null";
        String s = String.valueOf(value);
        StringBuilder sb = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (c < 0x20) {
                        sb.append(String.format("\\u%04x", (int) c));
                    } else {
                        sb.append(c);
                    }
            }
        }
        return sb.append('"').toString();
    }

    private static String jsonNum(double v) {
        if (Double.isNaN(v) || Double.isInfinite(v)) return "null";
        return Double.toString(v);
    }

    private static String jsonNumArr(double[] arr) {
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < arr.length; i++) {
            if (i > 0) sb.append(',');
            sb.append(jsonNum(arr[i]));
        }
        return sb.append(']').toString();
    }

    private static String jsonStrArr(List<String> arr) {
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < arr.size(); i++) {
            if (i > 0) sb.append(',');
            sb.append(jsonStr(arr.get(i)));
        }
        return sb.append(']').toString();
    }

    private static int axisIndex(String axis) {
        if ("x".equals(axis)) return 0;
        if ("y".equals(axis)) return 1;
        if ("z".equals(axis)) return 2;
        return -1;
    }

    private static double[] normalFor(String axis) {
        if ("x".equals(axis)) return new double[]{1.0, 0.0, 0.0};
        if ("y".equals(axis)) return new double[]{0.0, 1.0, 0.0};
        return new double[]{0.0, 0.0, 1.0};
    }

    private static String planeNameFor(String axis) {
        if ("x".equals(axis)) return "yz";
        if ("y".equals(axis)) return "zx";
        return "xy";
    }

    private static boolean validId(String id) {
        return id != null && id.matches("[A-Za-z0-9][A-Za-z0-9_.-]{0,31}");
    }

    /** Parse "id:axis:position,id:axis:position". Returns null on invalid config. */
    private static List<String[]> parsePlaneSpecs(String raw) {
        List<String[]> out = new ArrayList<String[]>();
        java.util.Set<String> seen = new java.util.HashSet<String>();
        String[] parts = raw.split(",");
        for (String part : parts) {
            String p = part.trim();
            if (p.isEmpty()) continue;
            String[] f = p.split(":", -1);
            if (f.length != 3) return null;
            String id = f[0].trim();
            String axis = f[1].trim().toLowerCase(Locale.ROOT);
            String pos = f[2].trim().toLowerCase(Locale.ROOT);
            if (!validId(id) || axisIndex(axis) < 0 || pos.isEmpty()) return null;
            if (!seen.add(id)) return null;
            out.add(new String[]{id, axis, pos});
        }
        return out.isEmpty() ? null : out;
    }

    private static void atomicWrite(Path target, String text) throws Exception {
        Path tmp = target.resolveSibling(target.getFileName().toString() + ".tmp");
        Files.write(tmp, text.getBytes(StandardCharsets.UTF_8));
        try {
            Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING,
                    StandardCopyOption.ATOMIC_MOVE);
        } catch (Exception e) {
            Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING);
        }
    }

    private static String colHeader(XyzInternalTable table, int c) {
        try {
            return safe(table.getColumnName(c));
        } catch (Throwable t) {
            return "";
        }
    }

    /** Find the column index whose header matches one of the given prefixes. */
    private static int findColumn(String[] headers, String[] prefixes, String exactLower) {
        for (int i = 0; i < headers.length; i++) {
            String h = headers[i] == null ? "" : headers[i].trim();
            String low = h.toLowerCase(Locale.ROOT);
            if (exactLower != null && low.equals(exactLower)) return i;
            for (String p : prefixes) {
                if (low.startsWith(p.toLowerCase(Locale.ROOT))) return i;
            }
        }
        return -1;
    }

    @Override
    public void execute() {
        long t0 = System.currentTimeMillis();
        String outRaw = env("CFDAUTOPIPE_SLICE_OUT", System.getProperty("user.dir"));
        Path outDir = Paths.get(outRaw);
        Path manifestPath = outDir.resolve("macro_field_slices.json");
        StringBuilder planesJson = new StringBuilder("[");
        List<String> errors = new ArrayList<String>();
        String status = "failed";
        String errorMsg = null;
        double[] bounds = null;
        double[] center = null;
        String centerSource = "";
        String simPath = env("CFDAUTOPIPE_SLICE_SIM", "");
        String dimension = env("CFDAUTOPIPE_SLICE_DIMENSION", "3d");
        List<String> regionNames = new ArrayList<String>();
        String starVersion = "";
        String vmagName = "", pressureName = "", positionName = "";
        int planeCount = 0;
        boolean firstPlane = true;
        try {
            Files.createDirectories(outDir);
            if (simPath.isEmpty()) throw new IllegalArgumentException("CFDAUTOPIPE_SLICE_SIM is empty");
            File simFile = new File(simPath);
            if (!simFile.isFile()) throw new IllegalArgumentException("simulation file not found");
            log("opening existing simulation (read-only, no saveState): " + simFile.getName());
            Simulation sim = new Simulation(simFile.getCanonicalPath());
            try { starVersion = safe(sim.getStarVersion()); } catch (Throwable t) { starVersion = ""; }
            log("opened star_version=" + starVersion);

            // ---- field functions (Velocity Magnitude is STAR's own magnitude function)
            FieldFunctionManager ffm = sim.getFieldFunctionManager();
            FieldFunction velocity = null, vmag = null, pressure = null, positionFf = null;
            try { velocity = ffm.getFunction("Velocity"); } catch (Throwable t) { velocity = null; }
            if (velocity != null) {
                try { vmag = velocity.getMagnitudeFunction(); } catch (Throwable t) { vmag = null; }
            }
            if (vmag == null) {
                try { vmag = ffm.getFunction("VelocityMagnitude"); } catch (Throwable t) { vmag = null; }
            }
            try { pressure = ffm.getFunction("Pressure"); } catch (Throwable t) { pressure = null; }
            try { positionFf = ffm.getFunction("Position"); } catch (Throwable t) { positionFf = null; }
            if (vmag == null) errors.add("field function Velocity Magnitude unavailable (Velocity/ VelocityMagnitude not found)");
            if (pressure == null) errors.add("field function Pressure unavailable");
            if (positionFf == null) errors.add("field function Position unavailable");
            if (vmag != null) vmagName = safe(vmag.getFunctionName());
            if (pressure != null) pressureName = safe(pressure.getFunctionName());
            if (positionFf != null) positionName = safe(positionFf.getFunctionName());
            log("fields vmag=" + (vmag == null ? "null" : vmag.getFunctionName())
                    + " pressure=" + (pressure == null ? "null" : pressure.getFunctionName())
                    + " position=" + (positionFf == null ? "null" : positionFf.getFunctionName()));

            // ---- regions + domain bounds from the real FV representation
            Collection<Region> regions = sim.getRegionManager().getRegions();
            if (regions == null || regions.isEmpty()) throw new IllegalStateException("simulation has no regions");
            Representation rep = sim.getRepresentationManager().getDefaultFvRepresentation();
            if (rep == null) throw new IllegalStateException("no default finite-volume representation");
            double xmin = Double.POSITIVE_INFINITY, xmax = Double.NEGATIVE_INFINITY;
            double ymin = Double.POSITIVE_INFINITY, ymax = Double.NEGATIVE_INFINITY;
            double zmin = Double.POSITIVE_INFINITY, zmax = Double.NEGATIVE_INFINITY;
            for (Region r : regions) {
                regionNames.add(safe(r.getPresentationName()));
                try {
                    double[] e = rep.getRegionExtents(r);
                    if (e != null && e.length >= 6) {
                        xmin = Math.min(xmin, e[0]); xmax = Math.max(xmax, e[1]);
                        ymin = Math.min(ymin, e[2]); ymax = Math.max(ymax, e[3]);
                        zmin = Math.min(zmin, e[4]); zmax = Math.max(zmax, e[5]);
                    }
                } catch (Throwable t) {
                    errors.add("region extents failed for " + safe(r.getPresentationName()) + ": " + t);
                }
            }
            if (!(xmin <= xmax && ymin <= ymax && zmin <= zmax)) {
                throw new IllegalStateException("could not read finite region extents");
            }
            bounds = new double[]{xmin, xmax, ymin, ymax, zmin, zmax};
            center = new double[]{0.5 * (xmin + xmax), 0.5 * (ymin + ymax), 0.5 * (zmin + zmax)};
            centerSource = "fv_region_extents";
            String centerEnv = env("CFDAUTOPIPE_SLICE_CENTER", "");
            if (!centerEnv.isEmpty()) {
                String[] c = centerEnv.split(",");
                if (c.length == 3) {
                    try {
                        center = new double[]{Double.parseDouble(c[0].trim()),
                                Double.parseDouble(c[1].trim()), Double.parseDouble(c[2].trim())};
                        centerSource = "env_override";
                    } catch (Exception e) {
                        errors.add("invalid CFDAUTOPIPE_SLICE_CENTER ignored: " + centerEnv);
                    }
                } else {
                    errors.add("invalid CFDAUTOPIPE_SLICE_CENTER ignored: " + centerEnv);
                }
            }
            log("bounds x=[" + xmin + "," + xmax + "] y=[" + ymin + "," + ymax + "] z=[" + zmin + "," + zmax + "]");
            log("center " + center[0] + "," + center[1] + "," + center[2] + " source=" + centerSource);

            String planesRaw = env("CFDAUTOPIPE_SLICE_PLANES", DEFAULT_PLANES);
            List<String[]> specs = parsePlaneSpecs(planesRaw);
            if (specs == null) {
                throw new IllegalArgumentException("invalid CFDAUTOPIPE_SLICE_PLANES: " + planesRaw);
            }

            int okPlanes = 0;
            for (String[] spec : specs) {
                String id = spec[0];
                String axis = spec[1];
                String posRaw = spec[2];
                int ai = axisIndex(axis);
                StringBuilder pj = new StringBuilder();
                pj.append("{\"id\":").append(jsonStr(id))
                  .append(",\"axis\":").append(jsonStr(axis))
                  .append(",\"plane\":").append(jsonStr(planeNameFor(axis)))
                  .append(",\"normal\":").append(jsonNumArr(normalFor(axis)));
                double position;
                if ("center".equals(posRaw)) {
                    position = center[ai];
                } else {
                    try {
                        position = Double.parseDouble(posRaw);
                    } catch (Exception e) {
                        errors.add("plane " + id + ": invalid position " + posRaw);
                        pj.append(",\"status\":\"failed\",\"error\":\"invalid position\",\"rows\":0}");
                        planesJson.append(firstPlane ? "" : ",").append(pj);
                        firstPlane = false; planeCount++;
                        continue;
                    }
                }
                double[] origin = new double[]{center[0], center[1], center[2]};
                origin[ai] = position;
                pj.append(",\"position\":").append(jsonNum(position))
                  .append(",\"origin\":").append(jsonNumArr(origin));
                PlaneSection plane = null;
                XyzInternalTable table = null;
                try {
                    plane = sim.getPartManager().createPlaneSection();
                    plane.setPresentationName("cfa_field_slice_" + id);
                    plane.getInputParts().setObjects(regions);
                    plane.setOrigin(new DoubleVector(origin));
                    plane.setOrientation(new DoubleVector(normalFor(axis)));
                    try { plane.setValueMode(ValueMode.SINGLE); } catch (Throwable ignored) { }

                    table = sim.getTableManager().createTable(XyzInternalTable.class);
                    table.setPresentationName("cfa_field_slice_" + id + "_table");
                    table.setRepresentation(rep);
                    table.applyRepresentation(rep);
                    Vector<FieldFunction> ffs = new Vector<FieldFunction>();
                    if (positionFf != null) ffs.add(positionFf);
                    if (vmag != null) ffs.add(vmag);
                    if (pressure != null) ffs.add(pressure);
                    if (ffs.isEmpty()) throw new IllegalStateException("no field functions available for export");
                    table.setFieldFunctions(ffs);
                    String vertexRaw = env("CFDAUTOPIPE_SLICE_VERTEX_DATA", "false").toLowerCase(Locale.ROOT);
                    boolean vertexData = vertexRaw.equals("1") || vertexRaw.equals("true")
                            || vertexRaw.equals("yes") || vertexRaw.equals("on");
                    table.setExtractVertexData(vertexData);
                    List<NamedObject> objs = new ArrayList<NamedObject>();
                    objs.add(plane);
                    table.setObjects(objs);
                    table.extract();

                    int rows = table.getRowCount();
                    int cols = table.getColumnCount();
                    String[] headers = new String[cols];
                    for (int c = 0; c < cols; c++) headers[c] = colHeader(table, c);
                    int cx = findColumn(headers, new String[]{"X ("}, "x");
                    int cy = findColumn(headers, new String[]{"Y ("}, "y");
                    int cz = findColumn(headers, new String[]{"Z ("}, "z");
                    int cvm = findColumn(headers, new String[]{"Velocity: Magnitude", "Velocity Magnitude", "Magnitude of Velocity"}, "velocitymagnitude");
                    int cp = findColumn(headers, new String[]{"Pressure ("}, "pressure");
                    if (cx < 0 || cy < 0 || cz < 0) {
                        throw new IllegalStateException("coordinate columns X/Y/Z not found in table header");
                    }
                    String csvName = id + ".csv";
                    File csvFile = outDir.resolve(csvName).toFile();
                    table.export(csvFile, ",");
                    if (!csvFile.isFile() || csvFile.length() <= 0) {
                        throw new IllegalStateException("CSV export produced no file/bytes");
                    }
                    pj.append(",\"status\":\"ok\",\"error\":null")
                      .append(",\"csv\":").append(jsonStr(csvName))
                      .append(",\"csv_bytes\":").append(csvFile.length())
                      .append(",\"rows\":").append(rows)
                      .append(",\"columns\":").append(jsonStrArr(java.util.Arrays.asList(headers)))
                      .append(",\"column_index\":{\"x\":").append(cx)
                      .append(",\"y\":").append(cy)
                      .append(",\"z\":").append(cz)
                      .append(",\"velocity-magnitude\":").append(cvm)
                      .append(",\"pressure\":").append(cp).append('}')
                      .append(",\"extract_vertex_data\":").append(table.getExtractVertexData())
                      .append('}');
                    okPlanes++;
                    log("plane " + id + " axis=" + axis + " position=" + position + " rows=" + rows
                            + " cols=" + cols + " csv_bytes=" + csvFile.length());
                } catch (Throwable t) {
                    String msg = t.getClass().getName() + ": " + safe(t.getMessage());
                    errors.add("plane " + id + ": " + msg);
                    pj.append(",\"status\":\"failed\",\"error\":").append(jsonStr(msg)).append(",\"rows\":0}");
                    log("plane " + id + " FAILED: " + msg);
                }
                planesJson.append(firstPlane ? "" : ",").append(pj);
                firstPlane = false;
                planeCount++;
            }
            planesJson.append(']');
            if (okPlanes == planeCount && planeCount > 0 && errors.isEmpty()) status = "ok";
            else if (okPlanes > 0) status = "partial";
            else status = "failed";
            log("planes_ok=" + okPlanes + "/" + planeCount + " status=" + status);
        } catch (Throwable t) {
            errorMsg = t.getClass().getName() + ": " + safe(t.getMessage());
            errors.add(errorMsg);
            if (planesJson.length() > 1 && planesJson.charAt(planesJson.length() - 1) != ']') planesJson.append(']');
            else if (planesJson.length() == 1) planesJson.append(']');
            log("FAILED " + errorMsg);
            t.printStackTrace(System.out);
        }

        // ---- manifest (always written, truthful status)
        StringBuilder m = new StringBuilder();
        m.append("{\n");
        m.append("  \"schema\": ").append(jsonStr(SCHEMA)).append(",\n");
        m.append("  \"status\": ").append(jsonStr(status)).append(",\n");
        m.append("  \"error\": ").append(errorMsg == null ? "null" : jsonStr(errorMsg)).append(",\n");
        m.append("  \"star_version\": ").append(jsonStr(starVersion)).append(",\n");
        m.append("  \"sim_file\": ").append(jsonStr(new File(simPath).getName())).append(",\n");
        m.append("  \"sim_bytes\": ").append(new File(simPath).isFile() ? new File(simPath).length() : 0).append(",\n");
        m.append("  \"sim_mtime_ms\": ").append(new File(simPath).isFile() ? new File(simPath).lastModified() : 0).append(",\n");
        m.append("  \"opened_existing_simulation\": true,\n");
        m.append("  \"saved_simulation\": false,\n");
        m.append("  \"solver_iterations\": 0,\n");
        m.append("  \"mesher_runs\": 0,\n");
        m.append("  \"dimension\": ").append(jsonStr(dimension)).append(",\n");
        m.append("  \"center\": ").append(center == null ? "null" : jsonNumArr(center)).append(",\n");
        m.append("  \"center_source\": ").append(jsonStr(centerSource)).append(",\n");
        m.append("  \"bounds\": ").append(bounds == null ? "null" : jsonNumArr(bounds)).append(",\n");
        m.append("  \"regions\": ").append(jsonStrArr(regionNames)).append(",\n");
        m.append("  \"representation\": \"Volume Mesh\",\n");
        m.append("  \"field_functions\": {\"velocity-magnitude\": ").append(jsonStr(vmagName))
         .append(", \"pressure\": ").append(jsonStr(pressureName))
         .append(", \"position\": ").append(jsonStr(positionName)).append("},\n");
        m.append("  \"planes\": ").append(planesJson).append(",\n");
        m.append("  \"errors\": ").append(jsonStrArr(errors)).append(",\n");
        m.append("  \"generated_at\": ").append(jsonStr(OffsetDateTime.now().toString())).append(",\n");
        m.append("  \"elapsed_ms\": ").append(System.currentTimeMillis() - t0).append("\n");
        m.append("}\n");
        try {
            atomicWrite(manifestPath, m.toString());
            log("MANIFEST=" + manifestPath.toAbsolutePath());
        } catch (Throwable t) {
            log("manifest write failed: " + t);
        }
        System.out.println("CFDAUTOPIPE_FIELD_SLICES_STATUS=" + status);
        System.out.flush();
    }
}
