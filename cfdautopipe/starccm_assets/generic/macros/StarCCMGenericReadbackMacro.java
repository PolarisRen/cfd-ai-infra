import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import star.base.neo.DoubleVector;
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
 * CFDAutoPipe config-driven STAR-CCM+ 2306 generic readback macro.
 *
 * Opens a saved .sim in THIS fresh server (never modifies it), reads mesh /
 * physics / material / boundary values / report values for the region and
 * report names taken from ``job_config.json`` (no hardcoded case names) and
 * writes ``readback_summary.json``.  For job mode=readback the opened file is
 * ``input_sim``; for mode=new|continue it is ``output.sim_file`` in the
 * working directory (the .sim saved by StarCCMGenericMacro).
 */
public class StarCCMGenericReadbackMacro extends StarMacro {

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

    private static JobError fail(String code, String message) { return new JobError(code, message); }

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
                double d = a[k];
                sb.append(Double.isNaN(d) || Double.isInfinite(d) ? "null" : Double.toString(d));
            }
            return sb.append("]").toString();
        }
        return jsonStr(String.valueOf(o));
    }

    private static void writeAtomic(String file, String content) throws IOException {
        Path target = Paths.get(file);
        Path tmp = Paths.get(file + ".tmp");
        Files.write(tmp, content.getBytes(StandardCharsets.UTF_8));
        try {
            Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
        } catch (Throwable t) {
            Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING);
        }
    }

    private static void writeJson(String file, Object doc) {
        try {
            writeAtomic(file, toJson(doc) + "\n");
        } catch (Throwable t) {
            System.out.println("CFDAUTOPIPE_GEN_RB_WRITE_ERROR=" + file + ":" + t.getClass().getName()
                    + ": " + t.getMessage());
        }
    }

    private static String STAGE = "start";

    private static void mark(String key, String value) {
        System.out.println("CFDAUTOPIPE_GEN_RB_" + key + "=" + value);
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
        if (v == null || v.trim().length() == 0) throw fail("missing_config_key", key + " is required");
        return v;
    }

    private static Map<String, Object> loadJob() throws IOException {
        Path p = Paths.get("job_config.json");
        if (!Files.isRegularFile(p)) throw fail("job_config_missing", "job_config.json not found in cwd");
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
            throw fail("schema_unsupported", "job_config.schema=" + schema);
        }
        return job;
    }

    private static String simpleType(Object o) { return o == null ? "null" : o.getClass().getSimpleName(); }

    private static Region pickRegion(Simulation sim, Map<String, Object> job) {
        String wanted = strAt(job, "region", "");
        Collection<Region> regions = sim.getRegionManager().getRegions();
        if (regions == null || regions.isEmpty()) throw fail("no_region", "simulation has no fluid region");
        if (wanted != null && wanted.trim().length() > 0) {
            for (Region r : regions) {
                if (wanted.equals(r.getPresentationName())) return r;
            }
            throw fail("region_not_found", "region '" + wanted + "' not found in saved sim");
        }
        if (regions.size() > 1) {
            throw fail("multiple_regions_not_supported", "saved sim has " + regions.size()
                    + " regions; job_config.region must name one");
        }
        return regions.iterator().next();
    }

    private static double valueOf(ConstantMaterialPropertyMethod m, List<Object> warnings, String what) {
        try {
            return m.getQuantity().getValue();
        } catch (Throwable t) {
            warnings.add(what + "_read_failed:" + t.getClass().getName() + ": " + t.getMessage());
            return Double.NaN;
        }
    }

    @Override
    public void execute() {
        mark("BEGIN", "generic_readback");
        Simulation sim = null;
        try {
            Map<String, Object> job = loadJob();
            String mode = strAt(job, "mode", "");
            String simPath;
            if ("readback".equals(mode)) {
                simPath = requiredStr(job, "input_sim");
            } else {
                simPath = requiredStr(mapAt(job, "output"), "sim_file");
            }
            STAGE = "open";
            File simFile = new File(simPath);
            mark("SIM_EXISTS", String.valueOf(simFile.isFile()));
            if (!simFile.isFile()) throw fail("sim_file_missing", "sim file not found: " + simPath);
            mark("SIM_BYTES", String.valueOf(simFile.length()));
            try {
                sim = new Simulation(simFile.getCanonicalPath());
            } catch (Throwable t) {
                throw fail("sim_open_failed", t.getClass().getName() + ": " + t.getMessage());
            }
            mark("REOPENED_IN_NEW_SERVER", "true");

            List<Object> warnings = new ArrayList<Object>();
            Map<String, Object> out = new LinkedHashMap<String, Object>();
            out.put("schema", "starccm.generic.readback.v1");
            out.put("mode", mode);
            out.put("sim_file", simFile.getName());
            out.put("sim_bytes", Long.valueOf(simFile.length()));
            out.put("reopened_in_new_server", Boolean.TRUE);
            out.put("sim_name", sim.getPresentationName());
            out.put("star_version", String.valueOf(sim.getStarVersion()));

            STAGE = "regions";
            Region region = pickRegion(sim, job);
            Collection<Region> allRegions = sim.getRegionManager().getRegions();
            List<Object> regionNames = new ArrayList<Object>();
            for (Region r : allRegions) regionNames.add(r.getPresentationName());
            Map<String, Object> regionInfo = new LinkedHashMap<String, Object>();
            regionInfo.put("name", region.getPresentationName());
            regionInfo.put("count", Integer.valueOf(allRegions.size()));
            out.put("region", regionInfo);
            out.put("regions", regionNames);
            mark("REGION", region.getPresentationName());

            STAGE = "boundaries";
            List<Object> boundaryList = new ArrayList<Object>();
            for (Region r : allRegions) {
                for (Boundary b : r.getBoundaryManager().getBoundaries()) {
                    Map<String, Object> item = new LinkedHashMap<String, Object>();
                    item.put("name", b.getPresentationName());
                    item.put("type", b.getBoundaryType() == null ? ""
                            : b.getBoundaryType().getClass().getSimpleName());
                    item.put("region", r.getPresentationName());
                    boundaryList.add(item);
                }
            }
            out.put("boundaries", boundaryList);
            StringBuilder boundText = new StringBuilder();
            for (Object bo : boundaryList) {
                Map<String, Object> bm = asMap(bo, "boundary");
                if (boundText.length() > 0) boundText.append(",");
                boundText.append(bm.get("name")).append(":").append(bm.get("type"));
            }
            out.put("boundaries_text", boundText.toString());
            mark("BOUNDARIES", boundText.toString());

            STAGE = "physics";
            PhysicsContinuum pc = null;
            for (Continuum c : sim.getContinuumManager().getObjects()) {
                if (c instanceof PhysicsContinuum) { pc = (PhysicsContinuum) c; break; }
            }
            if (pc == null) throw fail("no_physics_continuum", "no PhysicsContinuum in saved sim");
            ModelManager mm = pc.getModelManager();
            Map<String, Object> physics = new LinkedHashMap<String, Object>();
            physics.put("3d", Boolean.valueOf(mm.hasModel(ThreeDimensionalModel.class) != null));
            physics.put("steady", Boolean.valueOf(mm.hasModel(SteadyModel.class) != null));
            physics.put("gas", Boolean.valueOf(mm.hasModel(SingleComponentGasModel.class) != null));
            physics.put("segregated_flow", Boolean.valueOf(mm.hasModel(SegregatedFlowModel.class) != null));
            physics.put("constant_density", Boolean.valueOf(mm.hasModel(ConstantDensityModel.class) != null));
            physics.put("laminar", Boolean.valueOf(mm.hasModel(LaminarModel.class) != null));
            physics.put("turbulent", Boolean.valueOf(mm.hasModel(TurbulentModel.class) != null));
            physics.put("rans", Boolean.valueOf(mm.hasModel(RansTurbulenceModel.class) != null));
            physics.put("sst_kw", Boolean.valueOf(mm.hasModel(SstKwTurbModel.class) != null));
            physics.put("kw_all_yplus_wall_treatment",
                    Boolean.valueOf(mm.hasModel(KwAllYplusWallTreatment.class) != null));
            out.put("physics", physics);

            Map<String, Object> materialInfo = new LinkedHashMap<String, Object>();
            try {
                SingleComponentGasModel gasModel = mm.getModel(SingleComponentGasModel.class);
                if (gasModel == null) throw new IllegalStateException("SingleComponentGasModel missing");
                Gas gas = (Gas) gasModel.getMaterial();
                materialInfo.put("name", gas.getPresentationName());
                ConstantMaterialPropertyMethod dm = (ConstantMaterialPropertyMethod) gas.getMaterialProperties()
                        .getMaterialProperty(ConstantDensityProperty.class).getMethod();
                ConstantMaterialPropertyMethod vm = (ConstantMaterialPropertyMethod) gas.getMaterialProperties()
                        .getMaterialProperty(DynamicViscosityProperty.class).getMethod();
                double rho = valueOf(dm, warnings, "density");
                double mu = valueOf(vm, warnings, "viscosity");
                materialInfo.put("density_kg_m3", Double.isNaN(rho) ? null : Double.valueOf(rho));
                materialInfo.put("viscosity_pa_s", Double.isNaN(mu) ? null : Double.valueOf(mu));
            } catch (Throwable t) {
                warnings.add("material_read_failed:" + t.getClass().getName() + ": " + t.getMessage());
            }
            out.put("material", materialInfo);
            mark("PHYSICS", toJson(physics));

            STAGE = "mesh";
            Map<String, Object> mesh = new LinkedHashMap<String, Object>();
            try {
                FvRepresentation fv = (FvRepresentation)
                        sim.getRepresentationManager().getDefaultFvRepresentation();
                mesh.put("cells", Long.valueOf(fv.getCellCount()));
                mesh.put("interior_faces", Long.valueOf(fv.getInteriorFaceCount()));
                mesh.put("vertices", Long.valueOf(fv.getVertexCount()));
                FvRegion fvRegion = fv.getFvRegionManager().getFvRegion(region);
                mesh.put("fv_region_cells", Long.valueOf(fvRegion == null ? -1L : fvRegion.getCellCount()));
                List<Region> reportRegions = new ArrayList<Region>();
                reportRegions.add(region);
                mesh.put("report", String.valueOf(fv.generateMeshReport(reportRegions)));
            } catch (Throwable t) {
                warnings.add("mesh_stats_failed:" + t.getClass().getName() + ": " + t.getMessage());
            }
            try {
                MeshOperationManager mom = sim.get(MeshOperationManager.class);
                for (MeshOperation opObj : mom.getObjects()) {
                    if (!(opObj instanceof AutoMeshOperation)) continue;
                    AutoMeshOperation autoOp = (AutoMeshOperation) opObj;
                    AutoMeshDefaultValuesManager defs = autoOp.getDefaultValues();
                    BaseSize baseSize = defs.get(BaseSize.class);
                    NumPrismLayers layers = defs.get(NumPrismLayers.class);
                    PrismThickness thick = defs.get(PrismThickness.class);
                    PrismLayerStretching stretch = defs.get(PrismLayerStretching.class);
                    mesh.put("has_prism", Boolean.valueOf(autoOp.getMeshers().hasMesher(PrismAutoMesher.class) != null));
                    mesh.put("has_trimmer",
                            Boolean.valueOf(autoOp.getMeshers().hasMesher(TrimmerAutoMesher.class) != null));
                    mesh.put("base_size_m", baseSize == null ? null : Double.valueOf(baseSize.getValue()));
                    mesh.put("prism_layers", layers == null ? null : Integer.valueOf(layers.getNumLayers()));
                    mesh.put("prism_total_thickness",
                            thick == null ? null : String.valueOf(thick.getAbsoluteSizeValue()));
                    mesh.put("prism_stretching",
                            stretch == null ? null : Double.valueOf(stretch.getStretching()));
                    break;
                }
            } catch (Throwable t) {
                warnings.add("mesh_settings_read_failed:" + t.getClass().getName() + ": " + t.getMessage());
            }
            out.put("mesh", mesh);
            mark("MESH_CELLS", String.valueOf(mesh.get("cells")));

            STAGE = "reports";
            out.put("iteration", Integer.valueOf(sim.getSimulationIterator().getCurrentIteration()));
            mark("ITERATION", String.valueOf(out.get("iteration")));

            Map<String, Object> reports = new LinkedHashMap<String, Object>();
            Map<String, Object> reportsConfig = mapAt(job, "reports");
            ReportManager rm = sim.getReportManager();
            for (Object fo : listAt(reportsConfig, "force")) {
                String name = requiredStr(asMap(fo, "reports.force[]"), "name");
                Map<String, Object> item = new LinkedHashMap<String, Object>();
                item.put("type", "ForceReport");
                try {
                    Object o = rm.getReport(name);
                    if (o instanceof ForceReport) {
                        Vector3 v = ((ForceReport) o).getValue();
                        item.put("Fx", Double.valueOf(v.x));
                        item.put("Fy", Double.valueOf(v.y));
                        item.put("Fz", Double.valueOf(v.z));
                        mark("FORCE_" + name, v.x + "," + v.y + "," + v.z);
                    } else {
                        item.put("error", "report not found or wrong type: " + simpleType(o));
                    }
                } catch (Throwable t) {
                    item.put("error", t.getClass().getName() + ": " + t.getMessage());
                    warnings.add("force_read_failed:" + name + ":" + t.getClass().getName() + ": " + t.getMessage());
                }
                reports.put(name, item);
            }
            for (Object co : listAt(reportsConfig, "coefficient")) {
                String name = requiredStr(asMap(co, "reports.coefficient[]"), "name");
                Map<String, Object> item = new LinkedHashMap<String, Object>();
                item.put("type", "ForceCoefficientReport");
                try {
                    Object o = rm.getReport(name);
                    if (o instanceof ForceCoefficientReport) {
                        ForceCoefficientReport cr = (ForceCoefficientReport) o;
                        Vector3 c = cr.getValue();
                        item.put("CD", Double.valueOf(c.x));
                        item.put("CL", Double.valueOf(c.y));
                        item.put("Cz", Double.valueOf(c.z));
                        try {
                            item.put("CD_monitor", Double.valueOf(cr.getReportMonitorValue()));
                        } catch (Throwable ignored) {
                        }
                        mark("COEFF_" + name, c.x + "," + c.y + "," + c.z);
                    } else {
                        item.put("error", "report not found or wrong type: " + simpleType(o));
                    }
                } catch (Throwable t) {
                    item.put("error", t.getClass().getName() + ": " + t.getMessage());
                    warnings.add("coeff_read_failed:" + name + ":" + t.getClass().getName() + ": " + t.getMessage());
                }
                reports.put(name, item);
            }
            out.put("reports", reports);

            STAGE = "boundary_values";
            Map<String, Object> inlets = new LinkedHashMap<String, Object>();
            Map<String, Object> outlets = new LinkedHashMap<String, Object>();
            for (Object bo : listAt(job, "boundaries")) {
                Map<String, Object> spec = asMap(bo, "boundaries[]");
                String type = requiredStr(spec, "type");
                for (Object no : listAt(spec, "names")) {
                    String name = String.valueOf(no);
                    Boundary b;
                    try {
                        b = region.getBoundaryManager().getBoundary(name);
                    } catch (Throwable t) {
                        b = null;
                    }
                    if (b == null) {
                        warnings.add("configured_boundary_missing_in_sim:" + name);
                        continue;
                    }
                    if ("velocity-inlet".equals(type)) {
                        Map<String, Object> vals = new LinkedHashMap<String, Object>();
                        try {
                            VelocityMagnitudeProfile vmp = b.getValues().get(VelocityMagnitudeProfile.class);
                            double u = vmp.getMethod(ConstantScalarProfileMethod.class).getQuantity().getValue();
                            vals.put("velocity_m_s", Double.valueOf(u));
                        } catch (Throwable t) {
                            vals.put("velocity_m_s", null);
                            warnings.add("inlet_velocity_read_failed:" + name + ":" + t.getClass().getName()
                                    + ": " + t.getMessage());
                        }
                        inlets.put(name, vals);
                    } else if ("pressure-outlet".equals(type)) {
                        Map<String, Object> vals = new LinkedHashMap<String, Object>();
                        try {
                            StaticPressureProfile sp = b.getValues().get(StaticPressureProfile.class);
                            double p = sp.getMethod(ConstantScalarProfileMethod.class).getQuantity().getValue();
                            vals.put("pressure_pa", Double.valueOf(p));
                        } catch (Throwable t) {
                            vals.put("pressure_pa", null);
                            warnings.add("outlet_pressure_read_failed:" + name + ":" + t.getClass().getName()
                                    + ": " + t.getMessage());
                        }
                        outlets.put(name, vals);
                    }
                }
            }
            out.put("inlets", inlets);
            out.put("outlets", outlets);

            out.put("warnings", warnings);
            out.put("readback_ok", Boolean.TRUE);
            writeJson("readback_summary.json", out);
            mark("SUMMARY_READY", "true");
            mark("DONE", "true");
        } catch (Throwable t) {
            String code = (t instanceof JobError) ? ((JobError) t).code : "readback_exception";
            Map<String, Object> err = new LinkedHashMap<String, Object>();
            err.put("schema", "starccm.generic.readback_error.v1");
            err.put("code", code);
            err.put("stage", STAGE);
            err.put("message", t.getMessage() == null ? "" : String.valueOf(t.getMessage()));
            err.put("exception", t.getClass().getName());
            writeJson("readback_error.json", err);
            mark("ERROR_CODE", code);
            mark("ERROR_STAGE", STAGE);
            mark("ERROR", t.getClass().getName() + ": " + t.getMessage());
            t.printStackTrace(System.out);
            throw new RuntimeException("StarCCMGenericReadbackMacro failed [" + code + "] at " + STAGE
                    + ": " + t.getMessage(), t);
        } finally {
            if (sim != null) {
                try {
                    sim.kill();
                    mark("SERVER_KILLED", "true");
                } catch (Throwable t) {
                    mark("KILL_ERROR", t.getClass().getName() + ": " + t.getMessage());
                }
            }
        }
    }
}
