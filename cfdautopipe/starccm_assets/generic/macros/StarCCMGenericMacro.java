import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import star.base.neo.ClientVersion;
import star.base.neo.DoubleVector;
import star.base.neo.NamedObject;
import star.base.report.MonitorData;
import star.base.report.ReportManager;
import star.common.*;
import star.flow.*;
import star.kwturb.*;
import star.material.*;
import star.meshing.*;
import star.metrics.ThreeDimensionalModel;
import star.prismmesher.*;
import star.segregatedflow.SegregatedFlowModel;
import star.turbulence.*;
import star.trimmer.TrimmerAutoMesher;

/**
 * CFDAutoPipe config-driven STAR-CCM+ 2306 generic macro.
 *
 * The macro NEVER hardcodes geometry, region, boundary, report or material
 * names.  Everything is read from Python-generated ``job_config.json`` in the
 * process working directory:
 *
 *   mode=new       import STL -> regions -> physics -> boundaries -> mesh
 *                  (Resurfacer/Trimmer/Prism) -> reports -> bounded solve -> save
 *   mode=continue  reopen an existing .sim (input_sim), keep its setup, look up
 *                  the configured reports by name, solve additional iterations
 *                  and save to a NEW .sim file (output.sim_file must not exist)
 *
 * Supported physics are limited to the real-run verified set: 3D, steady,
 * constant-density single-component gas, segregated flow, laminar or
 * RANS SST k-omega with KwAllYplusWallTreatment.  Anything else fails closed
 * with a structured error (macro_error.json + CFDAUTOPIPE_GEN_ERROR* markers).
 * The readback phase is a separate macro (StarCCMGenericReadbackMacro.java).
 */
public class StarCCMGenericMacro extends StarMacro {

    // ------------------------------------------------------------------ JSON
    private static final class JsonParser {
        private final String s;
        private int i = 0;

        JsonParser(String text) { this.s = text; }

        Object parse() {
            Object v = value();
            ws();
            if (i != s.length()) throw new IllegalArgumentException("json_trailing_characters");
            return v;
        }

        private void ws() {
            while (i < s.length() && Character.isWhitespace(s.charAt(i))) i++;
        }

        private IllegalArgumentException err(String code) {
            return new IllegalArgumentException("json_parse_error:" + code + "@" + i);
        }

        private boolean peek(char c) { return i < s.length() && s.charAt(i) == c; }

        private void expectChar(char c) {
            if (!peek(c)) throw err("expected_" + c);
            i++;
        }

        private void expectWord(String w) {
            if (!s.startsWith(w, i)) throw err("expected_" + w);
            i += w.length();
        }

        private Object value() {
            ws();
            if (i >= s.length()) throw err("eof");
            char c = s.charAt(i);
            if (c == '{') return object();
            if (c == '[') return array();
            if (c == '"') return string();
            if (c == 't') { expectWord("true"); return Boolean.TRUE; }
            if (c == 'f') { expectWord("false"); return Boolean.FALSE; }
            if (c == 'n') { expectWord("null"); return null; }
            return number();
        }

        private Map<String, Object> object() {
            i++;
            Map<String, Object> m = new LinkedHashMap<String, Object>();
            ws();
            if (peek('}')) { i++; return m; }
            while (true) {
                ws();
                if (!peek('"')) throw err("object_key");
                String k = string();
                ws();
                expectChar(':');
                Object v = value();
                m.put(k, v);
                ws();
                if (peek(',')) { i++; continue; }
                if (peek('}')) { i++; return m; }
                throw err("object_end");
            }
        }

        private List<Object> array() {
            i++;
            List<Object> l = new ArrayList<Object>();
            ws();
            if (peek(']')) { i++; return l; }
            while (true) {
                l.add(value());
                ws();
                if (peek(',')) { i++; continue; }
                if (peek(']')) { i++; return l; }
                throw err("array_end");
            }
        }

        private String string() {
            expectChar('"');
            StringBuilder sb = new StringBuilder();
            while (i < s.length()) {
                char c = s.charAt(i++);
                if (c == '"') return sb.toString();
                if (c == '\\') {
                    if (i >= s.length()) throw err("escape_eof");
                    char e = s.charAt(i++);
                    switch (e) {
                        case '"': sb.append('"'); break;
                        case '\\': sb.append('\\'); break;
                        case '/': sb.append('/'); break;
                        case 'b': sb.append('\b'); break;
                        case 'f': sb.append('\f'); break;
                        case 'n': sb.append('\n'); break;
                        case 'r': sb.append('\r'); break;
                        case 't': sb.append('\t'); break;
                        case 'u':
                            if (i + 4 > s.length()) throw err("unicode_escape");
                            sb.append((char) Integer.parseInt(s.substring(i, i + 4), 16));
                            i += 4;
                            break;
                        default:
                            throw err("bad_escape");
                    }
                } else {
                    sb.append(c);
                }
            }
            throw err("unterminated_string");
        }

        private Double number() {
            int start = i;
            if (peek('-')) i++;
            while (i < s.length()) {
                char c = s.charAt(i);
                if ((c >= '0' && c <= '9') || c == '.' || c == 'e' || c == 'E' || c == '+' || c == '-') i++;
                else break;
            }
            if (i == start) throw err("number");
            return Double.valueOf(Double.parseDouble(s.substring(start, i)));
        }
    }

    private static final class JobError extends RuntimeException {
        private static final long serialVersionUID = 1L;
        final String code;

        JobError(String code, String message) {
            super(message);
            this.code = code;
        }
    }

    private static JobError fail(String code, String message) {
        return new JobError(code, message);
    }

    private static String jsonStr(String s) {
        if (s == null) return "null";
        StringBuilder sb = new StringBuilder("\"");
        for (int k = 0; k < s.length(); k++) {
            char c = s.charAt(k);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
                    else sb.append(c);
            }
        }
        return sb.append("\"").toString();
    }

    private static String jsonNum(double v) {
        if (Double.isNaN(v) || Double.isInfinite(v)) return "null";
        return Double.toString(v);
    }

    private static String toJson(Object o) {
        if (o == null) return "null";
        if (o instanceof String) return jsonStr((String) o);
        if (o instanceof Boolean) return ((Boolean) o).booleanValue() ? "true" : "false";
        if (o instanceof Number) {
            Number n = (Number) o;
            if (n instanceof Integer || n instanceof Long) return String.valueOf(n.longValue());
            double d = n.doubleValue();
            if (Double.isNaN(d) || Double.isInfinite(d)) return "null";
            return Double.toString(d);
        }
        if (o instanceof Map) {
            StringBuilder sb = new StringBuilder("{");
            boolean first = true;
            for (Map.Entry<?, ?> e : ((Map<?, ?>) o).entrySet()) {
                if (!first) sb.append(",");
                first = false;
                sb.append(jsonStr(String.valueOf(e.getKey()))).append(":").append(toJson(e.getValue()));
            }
            return sb.append("}").toString();
        }
        if (o instanceof Collection) {
            StringBuilder sb = new StringBuilder("[");
            boolean first = true;
            for (Object v : (Collection<?>) o) {
                if (!first) sb.append(",");
                first = false;
                sb.append(toJson(v));
            }
            return sb.append("]").toString();
        }
        if (o instanceof double[]) {
            double[] a = (double[]) o;
            StringBuilder sb = new StringBuilder("[");
            for (int k = 0; k < a.length; k++) {
                if (k > 0) sb.append(",");
                sb.append(jsonNum(a[k]));
            }
            return sb.append("]").toString();
        }
        return jsonStr(String.valueOf(o));
    }

    private static void writeAtomic(String file, String content) throws IOException {
        Path target = Paths.get(file);
        Path parent = target.toAbsolutePath().getParent();
        if (parent != null) Files.createDirectories(parent);
        Path tmp = Paths.get(file + ".tmp");
        Files.write(tmp, content.getBytes(StandardCharsets.UTF_8));
        try {
            Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING,
                    StandardCopyOption.ATOMIC_MOVE);
        } catch (Throwable t) {
            Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING);
        }
    }

    private static void writeJson(String file, Object doc) {
        try {
            writeAtomic(file, toJson(doc) + "\n");
        } catch (Throwable t) {
            System.out.println("CFDAUTOPIPE_GEN_WRITE_ERROR=" + file + ":"
                    + t.getClass().getName() + ": " + t.getMessage());
        }
    }

    // ------------------------------------------------------------- markers/events
    private static String STAGE = "start";
    private static String EVENTS_FILE = "events.jsonl";
    private static long EVENT_SEQ = 0L;

    private static void mark(String key, String value) {
        System.out.println("CFDAUTOPIPE_GEN_" + key + "=" + value);
    }

    private static void event(String name, String extraJson) {
        StringBuilder sb = new StringBuilder();
        sb.append("{\"seq\":").append(++EVENT_SEQ);
        sb.append(",\"ts_ms\":").append(System.currentTimeMillis());
        sb.append(",\"event\":").append(jsonStr(name));
        if (extraJson != null && extraJson.length() > 0) sb.append(",").append(extraJson);
        sb.append("}\n");
        try {
            Files.write(Paths.get(EVENTS_FILE), sb.toString().getBytes(StandardCharsets.UTF_8),
                    StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        } catch (Throwable ignored) {
        }
        System.out.println("CFDAUTOPIPE_GEN_EVENT=" + name);
    }

    private static void setStage(String stage) {
        STAGE = stage;
        event("stage", "\"stage\":" + jsonStr(stage));
        mark("STAGE", stage);
    }

    // ------------------------------------------------------------- config access
    private static Map<String, Object> asMap(Object o, String where) {
        if (!(o instanceof Map)) throw fail("invalid_config", where + " must be a JSON object");
        @SuppressWarnings("unchecked")
        Map<String, Object> m = (Map<String, Object>) o;
        return m;
    }

    private static List<Object> asList(Object o, String where) {
        if (!(o instanceof List)) throw fail("invalid_config", where + " must be a JSON array");
        @SuppressWarnings("unchecked")
        List<Object> l = (List<Object>) o;
        return l;
    }

    private static Map<String, Object> mapAt(Map<String, Object> m, String key) {
        Object o = m.get(key);
        if (o == null) throw fail("missing_config_key", key + " is required");
        return asMap(o, key);
    }

    private static List<Object> listAt(Map<String, Object> m, String key) {
        Object o = m.get(key);
        if (o == null) return new ArrayList<Object>();
        return asList(o, key);
    }

    private static String strAt(Map<String, Object> m, String key, String def) {
        Object o = m.get(key);
        if (o == null) return def;
        if (!(o instanceof String)) throw fail("invalid_config", key + " must be a string");
        return (String) o;
    }

    private static String requiredStr(Map<String, Object> m, String key) {
        String v = strAt(m, key, null);
        if (v == null || v.trim().length() == 0) {
            throw fail("missing_config_key", key + " is required");
        }
        return v;
    }

    private static double numAt(Map<String, Object> m, String key, double def) {
        Object o = m.get(key);
        if (o == null) return def;
        if (!(o instanceof Number)) throw fail("invalid_config", key + " must be a number");
        double v = ((Number) o).doubleValue();
        if (Double.isNaN(v) || Double.isInfinite(v)) {
            throw fail("invalid_config", key + " must be finite");
        }
        return v;
    }

    private static int intAt(Map<String, Object> m, String key, int def) {
        Object o = m.get(key);
        if (o == null) return def;
        if (!(o instanceof Number)) throw fail("invalid_config", key + " must be a number");
        return ((Number) o).intValue();
    }

    private static double[] vec3At(Map<String, Object> m, String key) {
        List<Object> l = asList(m.get(key), key);
        if (l.size() != 3) throw fail("invalid_config", key + " must have 3 numbers");
        double[] out = new double[3];
        for (int k = 0; k < 3; k++) {
            Object o = l.get(k);
            if (!(o instanceof Number)) throw fail("invalid_config", key + "[" + k + "] must be a number");
            out[k] = ((Number) o).doubleValue();
        }
        return out;
    }

    private static void rejectUnknownKeys(Map<String, Object> m, String where, String... allowed) {
        Set<String> ok = new LinkedHashSet<String>(Arrays.asList(allowed));
        for (String k : m.keySet()) {
            if (!ok.contains(k)) {
                throw fail("unknown_config_key", where + "." + k + " is not supported by this macro version");
            }
        }
    }

    private static Map<String, Object> loadJob() throws IOException {
        Path p = Paths.get("job_config.json");
        if (!Files.isRegularFile(p)) {
            throw fail("job_config_missing", "job_config.json not found in working directory");
        }
        String text = new String(Files.readAllBytes(p), StandardCharsets.UTF_8);
        if (text.length() > 0 && text.charAt(0) == '\uFEFF') text = text.substring(1);
        Map<String, Object> job;
        try {
            job = asMap(new JsonParser(text).parse(), "job_config");
        } catch (IllegalArgumentException e) {
            throw fail("job_config_invalid_json", e.getMessage());
        }
        String schema = strAt(job, "schema", "");
        if (!"starccm.generic.job_config.v1".equals(schema)) {
            throw fail("schema_unsupported", "job_config.schema=" + schema
                    + " expected starccm.generic.job_config.v1");
        }
        rejectUnknownKeys(job, "job", "schema", "mode", "case_name", "project", "solver",
                "geometry", "physics", "mesh", "boundaries", "reports", "solve", "output",
                "input_sim", "region", "initial_velocity_m_s");
        return job;
    }

    // ----------------------------------------------------------- generic helpers
    private static String simpleType(Object o) { return o == null ? "null" : o.getClass().getSimpleName(); }

    private static Map<String, Object> vecMap(Vector3 v, String prefix) {
        Map<String, Object> m = new LinkedHashMap<String, Object>();
        if (v == null) {
            if ("force".equals(prefix)) {
                m.put("Fx", null); m.put("Fy", null); m.put("Fz", null);
            } else {
                m.put("CD", null); m.put("CL", null); m.put("Cz", null);
            }
        } else if ("force".equals(prefix)) {
            m.put("Fx", Double.valueOf(v.x)); m.put("Fy", Double.valueOf(v.y)); m.put("Fz", Double.valueOf(v.z));
        } else {
            m.put("CD", Double.valueOf(v.x)); m.put("CL", Double.valueOf(v.y)); m.put("Cz", Double.valueOf(v.z));
        }
        return m;
    }

    private static Map<String, Double> readResiduals(Simulation sim) {
        Map<String, Double> out = new LinkedHashMap<String, Double>();
        try {
            for (ResidualMonitor rm : sim.getMonitorManager().getResidualMonitors()) {
                try {
                    MonitorData md = rm.getAllSamples();
                    if (md == null) continue;
                    double[] y = md.getYValues();
                    if (y == null || y.length == 0) continue;
                    double v = y[y.length - 1];
                    if (Double.isFinite(v)) out.put(rm.getPresentationName(), Double.valueOf(v));
                } catch (Throwable ignored) {
                }
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    private static double maxResidual(Map<String, Double> residuals) {
        double mx = Double.NaN;
        for (Double v : residuals.values()) {
            if (v == null || !Double.isFinite(v.doubleValue())) continue;
            if (Double.isNaN(mx) || v.doubleValue() > mx) mx = v.doubleValue();
        }
        return mx;
    }

    private static String joinNames(Collection<String> names) {
        StringBuilder sb = new StringBuilder();
        for (String n : names) {
            if (sb.length() > 0) sb.append(",");
            sb.append(n);
        }
        return sb.toString();
    }

    private static Region pickRegion(Simulation sim, Map<String, Object> job) {
        String wanted = strAt(job, "region", "");
        Collection<Region> regions = sim.getRegionManager().getRegions();
        if (regions == null || regions.isEmpty()) {
            throw fail("no_region", "simulation has no fluid region");
        }
        if (wanted != null && wanted.trim().length() > 0) {
            for (Region r : regions) {
                if (wanted.equals(r.getPresentationName())) return r;
            }
            List<String> names = new ArrayList<String>();
            for (Region r : regions) names.add(r.getPresentationName());
            throw fail("region_not_found", "region '" + wanted + "' not found; available=" + joinNames(names));
        }
        if (regions.size() > 1) {
            List<String> names = new ArrayList<String>();
            for (Region r : regions) names.add(r.getPresentationName());
            throw fail("multiple_regions_not_supported",
                    "simulation has " + regions.size() + " regions (" + joinNames(names)
                            + "); set job_config.region explicitly (the rest of the setup is singular in v1)");
        }
        return regions.iterator().next();
    }

    private static final class BoundarySnapshot {
        final List<Object> list = new ArrayList<Object>();
        final Map<String, Object> types = new LinkedHashMap<String, Object>();
    }

    private static BoundarySnapshot boundaryTypeMap(Region region) {
        BoundarySnapshot out = new BoundarySnapshot();
        for (Boundary b : region.getBoundaryManager().getBoundaries()) {
            Map<String, Object> item = new LinkedHashMap<String, Object>();
            String type = b.getBoundaryType() == null ? "" : b.getBoundaryType().getClass().getSimpleName();
            item.put("name", b.getPresentationName());
            item.put("type", type);
            out.list.add(item);
            out.types.put(b.getPresentationName(), type);
        }
        return out;
    }

    // ------------------------------------------------------------------ physics
    private static void configurePhysics(Simulation sim, Region region, Map<String, Object> job,
                                         Map<String, Object> setup, List<Object> warnings) {
        Map<String, Object> ph = mapAt(job, "physics");
        String dimension = requiredStr(ph, "dimension");
        String timeModel = requiredStr(ph, "time");
        String flow = requiredStr(ph, "flow");
        String material = requiredStr(ph, "material");
        String turbulence = requiredStr(ph, "turbulence");
        if (!"3d".equals(dimension)) throw fail("unsupported_physics", "dimension=" + dimension + " (only 3d)");
        if (!"steady".equals(timeModel)) throw fail("unsupported_physics", "time=" + timeModel + " (only steady)");
        if (!"segregated".equals(flow)) throw fail("unsupported_physics", "flow=" + flow + " (only segregated)");
        if (!"constant-density-gas".equals(material)) {
            throw fail("unsupported_physics", "material=" + material
                    + " (only constant-density-gas is verified for the generic driver)");
        }
        if (!"laminar".equals(turbulence) && !"k-omega-sst".equals(turbulence)) {
            throw fail("unsupported_physics", "turbulence=" + turbulence + " (only laminar|k-omega-sst)");
        }
        double rho = numAt(ph, "density_kg_m3", Double.NaN);
        double mu = numAt(ph, "viscosity_pa_s", Double.NaN);
        if (!(rho > 0.0) || !(mu > 0.0)) throw fail("invalid_config", "density/viscosity must be > 0");
        double[] init = vec3At(ph, "initial_velocity_m_s");

        ContinuumManager cm = sim.getContinuumManager();
        PhysicsContinuum pc = null;
        for (Continuum c : cm.getObjects()) {
            if (c instanceof PhysicsContinuum) { pc = (PhysicsContinuum) c; break; }
        }
        if (pc == null) {
            pc = (PhysicsContinuum) cm.createContinuum(PhysicsContinuum.class);
            pc.setPresentationName("Physics");
        }
        ModelManager mm = pc.getModelManager();
        if (mm.hasModel(ThreeDimensionalModel.class) == null) pc.enable(ThreeDimensionalModel.class);
        if (mm.hasModel(SteadyModel.class) == null) pc.enable(SteadyModel.class);
        if (mm.hasModel(SingleComponentGasModel.class) == null) pc.enable(SingleComponentGasModel.class);
        if (mm.hasModel(SegregatedFlowModel.class) == null) pc.enable(SegregatedFlowModel.class);
        if (mm.hasModel(ConstantDensityModel.class) == null) pc.enable(ConstantDensityModel.class);
        if ("laminar".equals(turbulence)) {
            if (mm.hasModel(LaminarModel.class) == null) pc.enable(LaminarModel.class);
        } else {
            try {
                if (mm.hasModel(LaminarModel.class) != null) {
                    pc.disableModel((Model) mm.getModel(LaminarModel.class));
                }
            } catch (Throwable ignored) {
            }
            if (mm.hasModel(TurbulentModel.class) == null) pc.enable(TurbulentModel.class);
            if (mm.hasModel(RansTurbulenceModel.class) == null) pc.enable(RansTurbulenceModel.class);
            if (mm.hasModel(KOmegaTurbulence.class) == null) pc.enable(KOmegaTurbulence.class);
            if (mm.hasModel(SstKwTurbModel.class) == null) pc.enable(SstKwTurbModel.class);
            if (mm.hasModel(KwAllYplusWallTreatment.class) == null) pc.enable(KwAllYplusWallTreatment.class);
        }
        SingleComponentGasModel gasModel = mm.getModel(SingleComponentGasModel.class);
        if (gasModel == null) throw fail("physics_setup_failed", "SingleComponentGasModel missing after enable");
        Gas gas = (Gas) gasModel.getMaterial();
        try {
            ConstantMaterialPropertyMethod densityMethod = (ConstantMaterialPropertyMethod) gas
                    .getMaterialProperties().getMaterialProperty(ConstantDensityProperty.class).getMethod();
            densityMethod.getQuantity().setValue(rho);
            ConstantMaterialPropertyMethod viscosityMethod = (ConstantMaterialPropertyMethod) gas
                    .getMaterialProperties().getMaterialProperty(DynamicViscosityProperty.class).getMethod();
            viscosityMethod.getQuantity().setValue(mu);
        } catch (Throwable t) {
            throw fail("material_setup_failed", t.getClass().getName() + ": " + t.getMessage());
        }
        region.setPhysicsContinuum(pc);
        try {
            VelocityProfile initProfile = pc.getInitialConditions().get(VelocityProfile.class);
            initProfile.getMethod(ConstantVectorProfileMethod.class).getQuantity()
                    .setComponents(init[0], init[1], init[2]);
        } catch (Throwable t) {
            throw fail("initial_velocity_failed", t.getClass().getName() + ": " + t.getMessage());
        }
        setup.put("region", region.getPresentationName());
        setup.put("physics", new LinkedHashMap<String, Object>() {{
            put("dimension", "3d");
            put("time", "steady");
            put("flow", "segregated");
            put("material", "constant-density-gas");
            put("turbulence", String.valueOf(ph.get("turbulence")));
            put("density_kg_m3", Double.valueOf(rho));
            put("viscosity_pa_s", Double.valueOf(mu));
            put("initial_velocity_m_s", new double[] {init[0], init[1], init[2]});
            put("energy", Boolean.FALSE);
        }});
        Map<String, Object> flags = new LinkedHashMap<String, Object>();
        flags.put("3d", Boolean.valueOf(mm.hasModel(ThreeDimensionalModel.class) != null));
        flags.put("steady", Boolean.valueOf(mm.hasModel(SteadyModel.class) != null));
        flags.put("gas", Boolean.valueOf(mm.hasModel(SingleComponentGasModel.class) != null));
        flags.put("segregated_flow", Boolean.valueOf(mm.hasModel(SegregatedFlowModel.class) != null));
        flags.put("constant_density", Boolean.valueOf(mm.hasModel(ConstantDensityModel.class) != null));
        flags.put("laminar", Boolean.valueOf(mm.hasModel(LaminarModel.class) != null));
        flags.put("turbulent", Boolean.valueOf(mm.hasModel(TurbulentModel.class) != null));
        flags.put("rans", Boolean.valueOf(mm.hasModel(RansTurbulenceModel.class) != null));
        flags.put("sst_kw", Boolean.valueOf(mm.hasModel(SstKwTurbModel.class) != null));
        flags.put("kw_all_yplus_wall_treatment",
                Boolean.valueOf(mm.hasModel(KwAllYplusWallTreatment.class) != null));
        setup.put("physics_flags", flags);
        setup.put("material_name", gas.getPresentationName());
    }

    // ---------------------------------------------------------------- boundaries
    private static void configureBoundaries(Region region, Map<String, Object> job, Map<String, Object> setup,
                                            List<Object> warnings) {
        List<Object> specs = listAt(job, "boundaries");
        if (specs.isEmpty()) throw fail("invalid_config", "boundaries must not be empty");
        boolean sst = "k-omega-sst".equals(strAt(mapAt(job, "physics"), "turbulence", "laminar"));
        Set<String> configured = new LinkedHashSet<String>();
        List<String> missing = new ArrayList<String>();
        for (Object so : specs) {
            Map<String, Object> spec = asMap(so, "boundaries[]");
            String type = requiredStr(spec, "type");
            List<Object> names = listAt(spec, "names");
            if (names.isEmpty()) throw fail("invalid_config", "boundaries[].names must not be empty");
            for (Object no : names) {
                String name = String.valueOf(no);
                Boundary b = region.getBoundaryManager().getBoundary(name);
                if (b == null) { missing.add(name); continue; }
                configured.add(name);
                try {
                    if ("velocity-inlet".equals(type)) {
                        b.setBoundaryType(InletBoundary.class);
                        double u = numAt(spec, "velocity_m_s", Double.NaN);
                        if (!(u > 0.0)) throw fail("invalid_config", "velocity-inlet " + name + " needs velocity_m_s>0");
                        VelocityMagnitudeProfile vmp = b.getValues().get(VelocityMagnitudeProfile.class);
                        vmp.getMethod(ConstantScalarProfileMethod.class).getQuantity().setValue(u);
                        // v1 verified path: velocity inlet inflow follows the boundary
                        // normal (STAR default); the driver rejects any non-+x direction
                        // for the x-min inlet templates (FlowDirection* conditions are not
                        // registered on the 2306 BoundaryValues, see docs).
                        if (sst) {
                            double ti = numAt(spec, "turbulence_intensity", 0.01);
                            double tvr = numAt(spec, "turbulent_viscosity_ratio", 10.0);
                            try {
                                TurbulenceIntensityProfile tip = b.getValues().get(TurbulenceIntensityProfile.class);
                                tip.getMethod(ConstantScalarProfileMethod.class).getQuantity().setValue(ti);
                                TurbulentViscosityRatioProfile tvp = b.getValues()
                                        .get(TurbulentViscosityRatioProfile.class);
                                tvp.getMethod(ConstantScalarProfileMethod.class).getQuantity().setValue(tvr);
                            } catch (Throwable t) {
                                warnings.add("inlet_turbulence_profiles_not_applied:" + name + ":"
                                        + t.getClass().getName() + ": " + t.getMessage());
                            }
                        }
                    } else if ("pressure-outlet".equals(type)) {
                        b.setBoundaryType(PressureBoundary.class);
                        double p = numAt(spec, "pressure_pa", 0.0);
                        StaticPressureProfile sp = b.getValues().get(StaticPressureProfile.class);
                        sp.getMethod(ConstantScalarProfileMethod.class).getQuantity().setValue(p);
                    } else if ("wall".equals(type)) {
                        b.setBoundaryType(WallBoundary.class);
                    } else if ("symmetry".equals(type)) {
                        b.setBoundaryType(SymmetryBoundary.class);
                    } else {
                        throw fail("unsupported_boundary_type", "boundary '" + name + "' type=" + type
                                + " (supported: velocity-inlet, pressure-outlet, wall, symmetry)");
                    }
                } catch (JobError e) {
                    throw e;
                } catch (Throwable t) {
                    throw fail("boundary_setup_failed", "boundary '" + name + "' type=" + type + ": "
                            + t.getClass().getName() + ": " + t.getMessage());
                }
            }
        }
        if (!missing.isEmpty()) {
            List<String> available = new ArrayList<String>();
            for (Boundary b : region.getBoundaryManager().getBoundaries()) {
                available.add(b.getPresentationName());
            }
            throw fail("boundary_not_found", "configured boundaries not present in region '"
                    + region.getPresentationName() + "': " + joinNames(missing)
                    + "; available=" + joinNames(available));
        }
        List<String> unlisted = new ArrayList<String>();
        for (Boundary b : region.getBoundaryManager().getBoundaries()) {
            if (!configured.contains(b.getPresentationName())) unlisted.add(b.getPresentationName());
        }
        if (!unlisted.isEmpty()) {
            warnings.add("unlisted_boundaries_keep_solver_defaults:" + joinNames(unlisted));
        }
        BoundarySnapshot bt = boundaryTypeMap(region);
        setup.put("boundaries", bt.list);
        setup.put("boundary_types", bt.types);
        setup.put("configured_boundaries", new ArrayList<Object>(configured));
        setup.put("unlisted_boundaries", new ArrayList<Object>(unlisted));
    }

    // ---------------------------------------------------------------------- mesh
    private static MeshPart importStl(Simulation sim, Map<String, Object> job, Map<String, Object> setup) {
        Map<String, Object> geo = mapAt(job, "geometry");
        String stlPath = requiredStr(geo, "stl");
        File stl = new File(stlPath);
        mark("STL_EXISTS", String.valueOf(stl.isFile()));
        if (!stl.isFile()) throw fail("stl_not_found", "geometry.stl does not exist: " + stlPath);
        mark("STL_BYTES", String.valueOf(stl.length()));
        sim.loadMeshing();
        try {
            Units unitsM = (Units) sim.getUnitsManager().getObject("m");
            PartImportManager importer = sim.get(PartImportManager.class);
            importer.importStlPart(stl.getCanonicalPath(), "OneSurfacePerPatch", unitsM, true, 1.0E-5);
            String partName = strAt(geo, "part_name", null);
            if (partName == null || partName.trim().length() == 0) {
                partName = stl.getName();
                int dot = partName.lastIndexOf('.');
                if (dot > 0) partName = partName.substring(0, dot);
            }
            MeshPart imported = (MeshPart) sim.get(SimulationPartManager.class).getPart(partName);
            if (imported == null) {
                throw fail("stl_part_not_found", "imported STL part '" + partName + "' not found");
            }
            setup.put("geometry_stl", stl.getName());
            setup.put("geometry_stl_bytes", Long.valueOf(stl.length()));
            setup.put("part_name", partName);
            return imported;
        } catch (JobError e) {
            throw e;
        } catch (Throwable t) {
            throw fail("stl_import_failed", t.getClass().getName() + ": " + t.getMessage());
        }
    }

    private static void configureMesh(Simulation sim, MeshPart imported, Region region,
                                      Map<String, Object> job, Map<String, Object> setup,
                                      List<Object> warnings) {
        Map<String, Object> mesh = mapAt(job, "mesh");
        List<Object> ops = listAt(mesh, "operations");
        if (ops.isEmpty()) throw fail("invalid_config", "mesh.operations must not be empty");
        List<String> classNames = new ArrayList<String>();
        boolean hasPrism = false;
        for (Object o : ops) {
            String op = String.valueOf(o);
            if ("resurfacer".equals(op)) classNames.add("star.resurfacer.ResurfacerAutoMesher");
            else if ("trimmer".equals(op)) classNames.add("star.trimmer.TrimmerAutoMesher");
            else if ("prism".equals(op)) { classNames.add("star.prismmesher.PrismAutoMesher"); hasPrism = true; }
            else throw fail("unsupported_mesh_operation", "mesh operation '" + op
                        + "' (supported: resurfacer|trimmer|prism)");
        }
        if (classNames.size() != new LinkedHashSet<String>(classNames).size()) {
            throw fail("invalid_config", "mesh.operations contains duplicates");
        }
        double baseSizeVal = numAt(mesh, "base_size_m", Double.NaN);
        if (!(baseSizeVal > 0.0)) throw fail("invalid_config", "mesh.base_size_m must be > 0");
        try {
            MeshOperationManager mom = sim.get(MeshOperationManager.class);
            Collection<GeometryPart> meshParts = new ArrayList<GeometryPart>();
            meshParts.add(imported);
            AutoMeshOperation op = mom.createAutoMeshOperation(classNames, meshParts);
            AutoMeshDefaultValuesManager defs = op.getDefaultValues();
            BaseSize baseSize = defs.get(BaseSize.class);
            if (baseSize == null) throw fail("mesh_setup_failed", "BaseSize default value unavailable");
            baseSize.setValue(baseSizeVal);
            NumPrismLayers numLayers = null;
            PrismThickness thickness = null;
            PrismLayerStretching stretching = null;
            if (hasPrism) {
                Units unitsM = (Units) sim.getUnitsManager().getObject("m");
                Map<String, Object> prism = mapAt(mesh, "prism");
                int layers = intAt(prism, "layers", -1);
                double total = numAt(prism, "total_thickness_m", Double.NaN);
                double stretch = numAt(prism, "stretching", Double.NaN);
                if (layers < 1 || !(total > 0.0) || !(stretch >= 1.0)) {
                    throw fail("invalid_config", "mesh.prism needs layers>=1, total_thickness_m>0, stretching>=1");
                }
                numLayers = defs.get(NumPrismLayers.class);
                thickness = defs.get(PrismThickness.class);
                stretching = defs.get(PrismLayerStretching.class);
                if (numLayers == null || thickness == null || stretching == null) {
                    throw fail("prism_settings_unavailable",
                            "PrismAutoMesher defaults unavailable in this STAR-CCM+ build");
                }
                numLayers.setNumLayers(layers);
                thickness.setAbsoluteSizeValue(total, unitsM);
                stretching.setStretching(stretch);
            }
            MeshPipelineController pipeline = sim.getMeshPipelineController();
            pipeline.initializeMeshPipeline();
            pipeline.generateSurfaceMesh();
            pipeline.generateVolumeMesh();
            if (!pipeline.didGenerateVolumeMesh()) {
                throw fail("volume_mesh_failed", "generateVolumeMesh returned false");
            }
            FvRepresentation fv = (FvRepresentation)
                    sim.getRepresentationManager().getDefaultFvRepresentation();
            long cells = fv.getCellCount();
            long faces = fv.getInteriorFaceCount();
            long vertices = fv.getVertexCount();
            FvRegion fvRegion = fv.getFvRegionManager().getFvRegion(region);
            long fvRegionCells = (fvRegion == null) ? -1L : fvRegion.getCellCount();
            List<Region> reportRegions = new ArrayList<Region>();
            reportRegions.add(region);
            Object meshReport = fv.generateMeshReport(reportRegions);
            try {
                java.io.PrintWriter rw = new java.io.PrintWriter("mesh_report.txt");
                rw.println(String.valueOf(meshReport));
                rw.close();
            } catch (Throwable ignored) {
            }
            Map<String, Object> meshOut = new LinkedHashMap<String, Object>();
            meshOut.put("cells", Long.valueOf(cells));
            meshOut.put("interior_faces", Long.valueOf(faces));
            meshOut.put("vertices", Long.valueOf(vertices));
            meshOut.put("fv_region_cells", Long.valueOf(fvRegionCells));
            meshOut.put("base_size_m", Double.valueOf(baseSize.getValue()));
            meshOut.put("prism_layers", numLayers == null ? null : Integer.valueOf(numLayers.getNumLayers()));
            meshOut.put("prism_total_thickness",
                    thickness == null ? null : String.valueOf(thickness.getAbsoluteSizeValue()));
            meshOut.put("prism_stretching",
                    stretching == null ? null : Double.valueOf(stretching.getStretching()));
            meshOut.put("has_prism", Boolean.valueOf(op.getMeshers().hasMesher(PrismAutoMesher.class) != null));
            meshOut.put("has_trimmer", Boolean.valueOf(op.getMeshers().hasMesher(TrimmerAutoMesher.class) != null));
            meshOut.put("operations", new ArrayList<Object>(ops));
            meshOut.put("mesh_report", String.valueOf(meshReport));
            setup.put("mesh", meshOut);
            mark("MESH_CELLS", String.valueOf(cells));
            mark("MESH_FACES", String.valueOf(faces));
            mark("MESH_VERTICES", String.valueOf(vertices));
            mark("MESH_BASE_SIZE_M", String.valueOf(baseSize.getValue()));
            mark("PRISM_LAYERS", numLayers == null ? "-1" : String.valueOf(numLayers.getNumLayers()));
            mark("PRISM_TOTAL_THICKNESS",
                    thickness == null ? "" : String.valueOf(thickness.getAbsoluteSizeValue()));
            mark("PRISM_STRETCHING", stretching == null ? "-1" : String.valueOf(stretching.getStretching()));
        } catch (JobError e) {
            throw e;
        } catch (Throwable t) {
            throw fail("mesh_setup_failed", t.getClass().getName() + ": " + t.getMessage());
        }
    }

    // -------------------------------------------------------------------- reports
    private static final class ReportHandles {
        final List<String> forceNames = new ArrayList<String>();
        final List<ForceReport> forceReports = new ArrayList<ForceReport>();
        final List<String> coeffNames = new ArrayList<String>();
        final List<ForceCoefficientReport> coeffReports = new ArrayList<ForceCoefficientReport>();
    }

    private static Boundary requireBoundary(Region region, String name) {
        Boundary b = region.getBoundaryManager().getBoundary(name);
        if (b == null) throw fail("report_boundary_not_found", "boundary '" + name + "' not in region");
        return b;
    }

    /** ReportManager.getReport(name) throws when absent in 2306; normalize to null. */
    private static Object findExistingReport(ReportManager rm, String name) {
        try {
            return rm.getReport(name);
        } catch (Throwable t) {
            return null;
        }
    }

    private static ReportHandles prepareReports(Simulation sim, Region region, Map<String, Object> job,
                                                boolean createNew, Map<String, Object> setup) {
        Map<String, Object> reports = mapAt(job, "reports");
        ReportHandles h = new ReportHandles();
        ReportManager rm = sim.getReportManager();
        List<Object> forceSpecs = listAt(reports, "force");
        List<Object> coeffSpecs = listAt(reports, "coefficient");
        List<Object> reportMeta = new ArrayList<Object>();
        try {
            for (Object fo : forceSpecs) {
                Map<String, Object> spec = asMap(fo, "reports.force[]");
                String name = requiredStr(spec, "name");
                String boundaryName = requiredStr(spec, "boundary");
                ForceReport fr;
                if (createNew) {
                    if (findExistingReport(rm, name) != null) {
                        throw fail("report_exists", "report '" + name + "' already exists");
                    }
                    fr = rm.createReport(ForceReport.class);
                    fr.setPresentationName(name);
                    fr.setObjects(Arrays.<NamedObject>asList(requireBoundary(region, boundaryName)));
                } else {
                    Object existing = findExistingReport(rm, name);
                    if (existing == null) throw fail("report_not_found", "report '" + name + "' not found in reopened sim");
                    if (!(existing instanceof ForceReport)) {
                        throw fail("report_type_mismatch", "report '" + name + "' is " + simpleType(existing)
                                + ", expected ForceReport");
                    }
                    fr = (ForceReport) existing;
                }
                h.forceNames.add(name);
                h.forceReports.add(fr);
                Map<String, Object> meta = new LinkedHashMap<String, Object>();
                meta.put("name", name);
                meta.put("type", "ForceReport");
                meta.put("boundary", boundaryName);
                reportMeta.add(meta);
            }
            for (Object co : coeffSpecs) {
                Map<String, Object> spec = asMap(co, "reports.coefficient[]");
                String name = requiredStr(spec, "name");
                String boundaryName = requiredStr(spec, "boundary");
                double rho = numAt(spec, "reference_density", Double.NaN);
                double u = numAt(spec, "reference_velocity", Double.NaN);
                double area = numAt(spec, "reference_area_m2", Double.NaN);
                if (!(rho > 0.0) || !(u > 0.0) || !(area > 0.0)) {
                    throw fail("invalid_config", "coefficient report '" + name
                            + "' needs positive reference_density/reference_velocity/reference_area_m2");
                }
                ForceCoefficientReport cr;
                if (createNew) {
                    if (findExistingReport(rm, name) != null) {
                        throw fail("report_exists", "report '" + name + "' already exists");
                    }
                    cr = rm.createReport(ForceCoefficientReport.class);
                    cr.setPresentationName(name);
                    cr.setObjects(Arrays.<NamedObject>asList(requireBoundary(region, boundaryName)));
                    cr.getReferenceDensity().setValue(rho);
                    cr.getReferenceVelocity().setValue(u);
                    cr.getReferenceArea().setValue(area);
                } else {
                    Object existing = findExistingReport(rm, name);
                    if (existing == null) throw fail("report_not_found", "report '" + name + "' not found in reopened sim");
                    if (!(existing instanceof ForceCoefficientReport)) {
                        throw fail("report_type_mismatch", "report '" + name + "' is " + simpleType(existing)
                                + ", expected ForceCoefficientReport");
                    }
                    cr = (ForceCoefficientReport) existing;
                    double r0 = cr.getReferenceDensity().getValue();
                    double u0 = cr.getReferenceVelocity().getValue();
                    double a0 = cr.getReferenceArea().getValue();
                    if (Math.abs(r0 - rho) > 1.0E-6 * Math.max(1.0, Math.abs(rho))
                            || Math.abs(u0 - u) > 1.0E-6 * Math.max(1.0, Math.abs(u))
                            || Math.abs(a0 - area) > 1.0E-6 * Math.max(1.0, Math.abs(area))) {
                        throw fail("report_reference_mismatch", "existing coefficient report '" + name
                                + "' reference values differ from job_config (rho=" + r0 + ",U=" + u0
                                + ",A=" + a0 + ")");
                    }
                }
                h.coeffNames.add(name);
                h.coeffReports.add(cr);
                Map<String, Object> meta = new LinkedHashMap<String, Object>();
                meta.put("name", name);
                meta.put("type", "ForceCoefficientReport");
                meta.put("boundary", boundaryName);
                meta.put("reference_density", Double.valueOf(rho));
                meta.put("reference_velocity", Double.valueOf(u));
                meta.put("reference_area_m2", Double.valueOf(area));
                reportMeta.add(meta);
            }
        } catch (JobError e) {
            throw e;
        } catch (Throwable t) {
            throw fail("report_setup_failed", t.getClass().getName() + ": " + t.getMessage());
        }
        setup.put("reports", reportMeta);
        return h;
    }

    private static Map<String, Object> sampleReports(ReportHandles h, List<Object> warnings) {
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        for (int k = 0; k < h.forceReports.size(); k++) {
            String name = h.forceNames.get(k);
            Map<String, Object> vm;
            try {
                vm = vecMap(h.forceReports.get(k).getValue(), "force");
                vm.put("type", "ForceReport");
            } catch (Throwable t) {
                warnings.add("force_report_value_failed:" + name + ":" + t.getClass().getName() + ": " + t.getMessage());
                vm = vecMap(null, "force");
                vm.put("type", "ForceReport");
                vm.put("error", String.valueOf(t.getMessage()));
            }
            out.put(name, vm);
        }
        for (int k = 0; k < h.coeffReports.size(); k++) {
            String name = h.coeffNames.get(k);
            Map<String, Object> vm;
            try {
                vm = vecMap(h.coeffReports.get(k).getValue(), "coeff");
                vm.put("type", "ForceCoefficientReport");
                try {
                    vm.put("CD_monitor", Double.valueOf(h.coeffReports.get(k).getReportMonitorValue()));
                } catch (Throwable ignored) {
                }
            } catch (Throwable t) {
                warnings.add("coeff_report_value_failed:" + name + ":" + t.getClass().getName() + ": " + t.getMessage());
                vm = vecMap(null, "coeff");
                vm.put("type", "ForceCoefficientReport");
                vm.put("error", String.valueOf(t.getMessage()));
            }
            out.put(name, vm);
        }
        return out;
    }

    private static Map<String, Object> primaryForces(ReportHandles h, Map<String, Object> reportsNow) {
        Map<String, Object> out = new LinkedHashMap<String, Object>();
        Map<String, Object> f = h.forceNames.isEmpty() ? null
                : asMap(reportsNow.get(h.forceNames.get(0)), "force_report");
        Map<String, Object> c = h.coeffNames.isEmpty() ? null
                : asMap(reportsNow.get(h.coeffNames.get(0)), "coeff_report");
        out.put("Fx", f == null ? null : f.get("Fx"));
        out.put("Fy", f == null ? null : f.get("Fy"));
        out.put("Fz", f == null ? null : f.get("Fz"));
        out.put("CD", c == null ? null : c.get("CD"));
        out.put("CL", c == null ? null : c.get("CL"));
        out.put("Cz", c == null ? null : c.get("Cz"));
        out.put("forces_complete", Boolean.valueOf(f != null && c != null));
        out.put("primary_force_report", h.forceNames.isEmpty() ? null : h.forceNames.get(0));
        out.put("primary_coefficient_report", h.coeffNames.isEmpty() ? null : h.coeffNames.get(0));
        return out;
    }

    private static double valueOf(Object o) {
        if (o instanceof Number) {
            double v = ((Number) o).doubleValue();
            return Double.isFinite(v) ? v : Double.NaN;
        }
        return Double.NaN;
    }

    // ---------------------------------------------------------------------- solve
    private static Map<String, Object> solveAndSave(Simulation sim, Map<String, Object> job, ReportHandles h,
                                                    Map<String, Object> setup, List<Object> warnings) throws IOException {
        Map<String, Object> solve = mapAt(job, "solve");
        int maxIter = intAt(solve, "max_iterations", -1);
        int chunkIter = intAt(solve, "chunk_iterations", 25);
        double resTarget = numAt(solve, "residual_target", 1.0E-4);
        double forceTol = numAt(solve, "force_rel_tol", 1.0E-3);
        int forceWindow = intAt(solve, "force_window_chunks", 4);
        long maxWallMs = (long) numAt(solve, "max_wall_ms", 240000.0);
        if (maxIter < 1) throw fail("invalid_config", "solve.max_iterations must be >= 1");
        if (chunkIter < 1) chunkIter = 1;
        if (chunkIter > maxIter) chunkIter = maxIter;
        if (forceWindow < 2) forceWindow = 2;
        setStage("solve");
        SimulationIterator iterator = sim.getSimulationIterator();
        int startIteration = iterator.getCurrentIteration();
        int executed = 0;
        int chunk = 0;
        int iteration = startIteration;
        long wallStart = System.nanoTime();
        String stopReason = "max_iterations";
        boolean converged = false;
        List<Object> historyRows = new ArrayList<Object>();
        List<Double> cdHistory = new ArrayList<Double>();
        Map<String, Object> lastReports = new LinkedHashMap<String, Object>();
        Map<String, Object> lastPrimary = new LinkedHashMap<String, Object>();
        Map<String, Double> lastResiduals = new LinkedHashMap<String, Double>();
        double lastMaxRes = Double.NaN;
        String historyFile = strAt(mapAt(job, "output"), "history_json", "force_history.json");
        String liveFile = "live_status.json";

        while (executed < maxIter) {
            int n = Math.min(chunkIter, maxIter - executed);
            long c0 = System.nanoTime();
            int before = iterator.getCurrentIteration();
            iterator.run(n, true);
            int cur = iterator.getCurrentIteration();
            long chunkWallMs = (System.nanoTime() - c0) / 1000000L;
            if (cur <= before) {
                stopReason = "iteration_not_advancing";
                warnings.add("iteration_not_advancing:before=" + before + ",after=" + cur);
                break;
            }
            iteration = cur;
            executed = cur - startIteration;
            chunk++;
            Map<String, Object> reportsNow = sampleReports(h, warnings);
            Map<String, Object> primary = primaryForces(h, reportsNow);
            Map<String, Double> residuals = readResiduals(sim);
            double maxRes = maxResidual(residuals);
            lastReports = reportsNow;
            lastPrimary = primary;
            lastResiduals = residuals;
            lastMaxRes = maxRes;
            long wallMs = (System.nanoTime() - wallStart) / 1000000L;

            Map<String, Object> row = new LinkedHashMap<String, Object>();
            row.put("iteration", Integer.valueOf(iteration));
            row.put("step", Integer.valueOf(executed));
            row.put("chunk", Integer.valueOf(chunk));
            row.put("wall_ms", Long.valueOf(chunkWallMs));
            row.put("forces", primary);
            row.put("reports", reportsNow);
            row.put("residuals", residuals);
            row.put("residual_max", Double.isNaN(maxRes) ? null : Double.valueOf(maxRes));
            historyRows.add(row);

            double cd = valueOf(primary.get("CD"));
            cdHistory.add(Double.valueOf(cd));

            Map<String, Object> hd = new LinkedHashMap<String, Object>();
            hd.put("schema", "starccm.generic.force_history.v1");
            hd.put("updated_ms", Long.valueOf(System.currentTimeMillis()));
            hd.put("max_iterations", Integer.valueOf(maxIter));
            hd.put("chunk_iterations", Integer.valueOf(chunkIter));
            hd.put("iteration_offset", Integer.valueOf(startIteration));
            hd.put("current_iteration", Integer.valueOf(iteration));
            hd.put("current_step", Integer.valueOf(executed));
            hd.put("stop_reason", "");
            hd.put("converged", Boolean.FALSE);
            hd.put("history", historyRows);
            writeJson(historyFile, hd);

            Map<String, Object> live = new LinkedHashMap<String, Object>();
            live.put("iteration", Integer.valueOf(iteration));
            live.put("step", Integer.valueOf(executed));
            live.put("max_iterations", Integer.valueOf(maxIter));
            live.put("chunk", Integer.valueOf(chunk));
            live.put("wall_ms", Long.valueOf(wallMs));
            live.put("residual_max", Double.isNaN(maxRes) ? null : Double.valueOf(maxRes));
            live.put("forces", primary);
            live.put("reports", reportsNow);
            live.put("residuals", residuals);
            writeJson(liveFile, live);

            event("chunk", "\"iteration\":" + iteration + ",\"step\":" + executed
                    + ",\"chunk\":" + chunk + ",\"chunk_wall_ms\":" + chunkWallMs
                    + ",\"wall_ms\":" + wallMs + ",\"residual_max\":" + jsonNum(maxRes)
                    + ",\"forces\":" + toJson(primary) + ",\"reports\":" + toJson(reportsNow)
                    + ",\"residuals\":" + toJson(residuals));
            mark("CHUNK", "iteration=" + iteration + " step=" + executed + " chunk=" + chunk
                    + " chunk_wall_ms=" + chunkWallMs + " wall_ms=" + wallMs
                    + " residual_max=" + jsonNum(maxRes) + " residuals=" + residuals.size());

            if (wallMs >= maxWallMs) { stopReason = "wall_time_budget"; break; }
            if (executed >= maxIter) { stopReason = "max_iterations"; break; }
            if (!residuals.isEmpty() && Double.isFinite(maxRes) && maxRes <= resTarget) {
                if (h.coeffReports.isEmpty()) {
                    converged = true;
                    stopReason = "converged_residuals";
                    break;
                }
                if (cdHistory.size() >= forceWindow) {
                    double mn = Double.POSITIVE_INFINITY;
                    double mx = Double.NEGATIVE_INFINITY;
                    double sum = 0.0;
                    int cnt = 0;
                    for (int k = cdHistory.size() - forceWindow; k < cdHistory.size(); k++) {
                        double v = cdHistory.get(k).doubleValue();
                        if (!Double.isFinite(v)) continue;
                        if (v < mn) mn = v;
                        if (v > mx) mx = v;
                        sum += v;
                        cnt++;
                    }
                    if (cnt == forceWindow) {
                        double mean = sum / cnt;
                        double relSpread = (mx - mn) / Math.max(Math.abs(mean), 1.0E-12);
                        mark("FORCE_WINDOW_SPREAD", String.valueOf(relSpread));
                        if (relSpread <= forceTol) {
                            converged = true;
                            stopReason = "converged_residual_and_force";
                            break;
                        }
                    }
                }
            }
        }
        long totalWallMs = (System.nanoTime() - wallStart) / 1000000L;

        Map<String, Object> hdFinal = new LinkedHashMap<String, Object>();
        hdFinal.put("schema", "starccm.generic.force_history.v1");
        hdFinal.put("updated_ms", Long.valueOf(System.currentTimeMillis()));
        hdFinal.put("max_iterations", Integer.valueOf(maxIter));
        hdFinal.put("chunk_iterations", Integer.valueOf(chunkIter));
        hdFinal.put("iteration_offset", Integer.valueOf(startIteration));
        hdFinal.put("current_iteration", Integer.valueOf(iteration));
        hdFinal.put("current_step", Integer.valueOf(executed));
        hdFinal.put("stop_reason", stopReason);
        hdFinal.put("converged", Boolean.valueOf(converged));
        hdFinal.put("history", historyRows);
        writeJson(historyFile, hdFinal);

        boolean residualsExported = false;
        try {
            new ResidualsDataExporter(sim).export(new File("residuals.csv"));
            residualsExported = new File("residuals.csv").isFile();
        } catch (Throwable t) {
            warnings.add("residuals_export_failed:" + t.getClass().getName() + ": " + t.getMessage());
        }

        setStage("save");
        Map<String, Object> outSpec = mapAt(job, "output");
        String simFileName = requiredStr(outSpec, "sim_file");
        File simOut = new File(simFileName);
        if (simOut.exists()) {
            throw fail("sim_output_exists", "refusing to overwrite existing .sim: " + simFileName);
        }
        try {
            sim.saveState(simOut.getAbsolutePath());
        } catch (Throwable t) {
            throw fail("sim_save_failed", t.getClass().getName() + ": " + t.getMessage());
        }
        mark("SAVE_BYTES", String.valueOf(simOut.length()));

        Map<String, Object> finalReports = sampleReports(h, warnings);
        Map<String, Object> finalPrimary = primaryForces(h, finalReports);
        Map<String, Double> finalResiduals = readResiduals(sim);
        double finalMaxRes = maxResidual(finalResiduals);

        Map<String, Object> sum = new LinkedHashMap<String, Object>();
        sum.put("schema", "starccm.generic.summary.v1");
        sum.put("mode", strAt(job, "mode", ""));
        sum.put("case_name", strAt(job, "case_name", ""));
        sum.put("stop_reason", stopReason);
        sum.put("converged", Boolean.valueOf(converged));
        sum.put("iterations", Integer.valueOf(executed));
        sum.put("iteration_offset", Integer.valueOf(startIteration));
        sum.put("total_iterations", Integer.valueOf(iteration));
        sum.put("max_iterations", Integer.valueOf(maxIter));
        sum.put("chunk_iterations", Integer.valueOf(chunkIter));
        sum.put("chunks", Integer.valueOf(chunk));
        sum.put("residual_target", Double.valueOf(resTarget));
        sum.put("force_rel_tol", Double.valueOf(forceTol));
        sum.put("force_window_chunks", Integer.valueOf(forceWindow));
        sum.put("total_wall_ms", Long.valueOf(totalWallMs));
        sum.put("final_residual_max", Double.isNaN(finalMaxRes) ? null : Double.valueOf(finalMaxRes));
        sum.put("final_residuals", finalResiduals);
        sum.put("final_forces", finalPrimary);
        sum.put("reports_final", finalReports);
        sum.put("sim_file", simOut.getName());
        sum.put("sim_bytes", Long.valueOf(simOut.length()));
        sum.put("residuals_csv_exists", Boolean.valueOf(residualsExported));
        sum.put("warnings", warnings);
        writeJson(strAt(outSpec, "summary_json", "macro_summary.json"), sum);
        mark("SUMMARY_READY", "true");
        mark("STOP_REASON", stopReason);
        mark("CONVERGED", String.valueOf(converged));
        mark("ITERATIONS", String.valueOf(executed));
        mark("TOTAL_ITERATIONS", String.valueOf(iteration));
        mark("FINAL_RESIDUAL_MAX", jsonNum(finalMaxRes));
        event("summary", "\"stop_reason\":" + jsonStr(stopReason) + ",\"converged\":" + converged
                + ",\"iterations\":" + executed + ",\"total_iterations\":" + iteration
                + ",\"final_forces\":" + toJson(finalPrimary)
                + ",\"final_residual_max\":" + jsonNum(finalMaxRes));
        mark("DONE", stopReason);
        return sum;
    }

    // --------------------------------------------------------------------- entry
    @Override
    public void execute() {
        Simulation ownedSim = null;
        List<Object> warnings = new ArrayList<Object>();
        try {
            Map<String, Object> job = loadJob();
            String mode = strAt(job, "mode", "");
            if (!("new".equals(mode) || "continue".equals(mode))) {
                throw fail("wrong_macro_for_mode", "StarCCMGenericMacro supports mode=new|continue, got '" + mode + "'");
            }
            EVENTS_FILE = strAt(mapAt(job, "output"), "events_jsonl", "events.jsonl");
            event("begin", "\"mode\":" + jsonStr(mode) + ",\"case_name\":"
                    + jsonStr(strAt(job, "case_name", "")));
            mark("BEGIN", "generic_" + mode);
            mark("MODE", mode);

            Simulation sim;
            if ("new".equals(mode)) {
                STAGE = "active_sim";
                sim = getActiveSimulation();
                if (sim == null) throw fail("no_active_simulation", "getActiveSimulation() returned null");
            } else {
                STAGE = "reopen_sim";
                String simPath = requiredStr(job, "input_sim");
                File f = new File(simPath);
                if (!f.isFile()) throw fail("input_sim_not_found", "input_sim does not exist: " + simPath);
                try {
                    sim = new Simulation(f.getCanonicalPath());
                } catch (Throwable t) {
                    throw fail("sim_open_failed", t.getClass().getName() + ": " + t.getMessage());
                }
                ownedSim = sim;
                mark("REOPENED_IN_NEW_SERVER", "true");
                mark("INPUT_SIM_BYTES", String.valueOf(f.length()));
                event("sim_opened", "\"sim_bytes\":" + f.length());
            }

            Map<String, Object> setup = new LinkedHashMap<String, Object>();
            setup.put("schema", "starccm.generic.setup.v1");
            setup.put("mode", mode);
            setup.put("case_name", strAt(job, "case_name", ""));
            setup.put("solver_version", ClientVersion.getVersion());
            setup.put("solver_product", ClientVersion.getInstalledProductVersionPlatform());

            ReportHandles handles;
            if ("new".equals(mode)) {
                STAGE = "import";
                setStage("import");
                MeshPart imported = importStl(sim, job, setup);
                RegionManager regionManager = sim.getRegionManager();
                Collection<GeometryPart> geomParts = new ArrayList<GeometryPart>();
                geomParts.add(imported);
                try {
                    regionManager.newRegionsFromParts(geomParts, "OneRegionPerPart", null,
                            "OneBoundaryPerPartSurface", null, true);
                } catch (Throwable t) {
                    throw fail("region_creation_failed", t.getClass().getName() + ": " + t.getMessage());
                }
                Region region = pickRegion(sim, job);
                setup.put("region", region.getPresentationName());

                STAGE = "physics";
                setStage("physics");
                configurePhysics(sim, region, job, setup, warnings);

                STAGE = "boundaries";
                setStage("boundaries");
                configureBoundaries(region, job, setup, warnings);

                STAGE = "mesh";
                setStage("mesh");
                configureMesh(sim, imported, region, job, setup, warnings);

                STAGE = "reports";
                setStage("reports");
                handles = prepareReports(sim, region, job, true, setup);
            } else {
                Region region = pickRegion(sim, job);
                setup.put("region", region.getPresentationName());
                Map<String, Object> ph = mapAt(job, "physics");
                Map<String, Object> phSetup = new LinkedHashMap<String, Object>();
                phSetup.put("dimension", requiredStr(ph, "dimension"));
                phSetup.put("time", requiredStr(ph, "time"));
                phSetup.put("flow", requiredStr(ph, "flow"));
                phSetup.put("material", requiredStr(ph, "material"));
                phSetup.put("turbulence", requiredStr(ph, "turbulence"));
                phSetup.put("density_kg_m3", Double.valueOf(numAt(ph, "density_kg_m3", Double.NaN)));
                phSetup.put("viscosity_pa_s", Double.valueOf(numAt(ph, "viscosity_pa_s", Double.NaN)));
                phSetup.put("initial_velocity_m_s", vec3At(ph, "initial_velocity_m_s"));
                setup.put("physics", phSetup);
                BoundarySnapshot bt = boundaryTypeMap(region);
                setup.put("boundaries", bt.list);
                setup.put("boundary_types", bt.types);
                setup.put("reports", new ArrayList<Object>());
                STAGE = "reports";
                setStage("reports");
                handles = prepareReports(sim, region, job, false, setup);
            }
            mark("SETUP_READY", "true");
            event("setup_ready", "\"region\":" + jsonStr(String.valueOf(setup.get("region"))));
            writeJson(strAt(mapAt(job, "output"), "setup_json", "macro_setup.json"), setup);

            solveAndSave(sim, job, handles, setup, warnings);
            mark("SUCCESS", "true");
        } catch (Throwable t) {
            String code = (t instanceof JobError) ? ((JobError) t).code : "macro_exception";
            Map<String, Object> err = new LinkedHashMap<String, Object>();
            err.put("schema", "starccm.generic.error.v1");
            err.put("code", code);
            err.put("stage", STAGE);
            err.put("message", t.getMessage() == null ? "" : String.valueOf(t.getMessage()));
            err.put("exception", t.getClass().getName());
            writeJson("macro_error.json", err);
            event("error", "\"code\":" + jsonStr(code) + ",\"stage\":" + jsonStr(STAGE)
                    + ",\"message\":" + jsonStr(String.valueOf(t.getMessage())));
            mark("ERROR_CODE", code);
            mark("ERROR_STAGE", STAGE);
            mark("ERROR", t.getClass().getName() + ": " + t.getMessage());
            t.printStackTrace(System.out);
            throw new RuntimeException("StarCCMGenericMacro failed [" + code + "] at " + STAGE + ": "
                    + t.getMessage(), t);
        } finally {
            if (ownedSim != null) {
                try {
                    ownedSim.kill();
                    mark("SERVER_KILLED", "true");
                } catch (Throwable t) {
                    mark("KILL_ERROR", t.getClass().getName() + ": " + t.getMessage());
                }
            }
        }
    }
}
