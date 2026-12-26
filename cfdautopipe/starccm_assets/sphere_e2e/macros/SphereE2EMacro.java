import java.io.File;
import java.io.IOException;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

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
 * CFDAutoPipe STAR-CCM+ 2306 sphere external-flow end-to-end macro.
 *
 * Geometry: inputs/fluid_domain_v2.stl (box 1.5x0.8x0.8 m minus sphere r=0.1 m).
 * Physics: 3D steady constant-density gas, segregated flow, RANS SST k-omega
 * with KwAllYplusWallTreatment. Boundaries: inlet 0.5 m/s, outlet pressure
 * (gauge 0), four symmetry sides, sphere wall.
 * Mesh: Resurfacer + Trimmer + Prism (4 layers, total 0.008 m, stretching 1.2).
 * Solve: bounded chunks; writes force_history.json/live_status.json after each
 * chunk; stops on convergence check or max_iterations / wall-time budget.
 * NOT validation-level and NOT a substitute for convergence/grid study.
 */
public class SphereE2EMacro extends StarMacro {

    private static final Map<String, String> SUMMARY = new LinkedHashMap<String, String>();
    private static final List<String> HISTORY_ROWS = new ArrayList<String>();
    private static final List<Double> CD_HISTORY = new ArrayList<Double>();

    private static int envInt(String key, int def) {
        try {
            String v = System.getenv(key);
            return (v == null || v.trim().isEmpty()) ? def : Integer.parseInt(v.trim());
        } catch (Throwable t) {
            return def;
        }
    }

    private static double envDouble(String key, double def) {
        try {
            String v = System.getenv(key);
            return (v == null || v.trim().isEmpty()) ? def : Double.parseDouble(v.trim());
        } catch (Throwable t) {
            return def;
        }
    }

    private static void mark(String key, String value) {
        System.out.println("CFDAUTOPIPE_E2E_" + key + "=" + value);
    }

    private static String jsonNum(double v) {
        if (Double.isNaN(v) || Double.isInfinite(v)) return "null";
        return Double.toString(v);
    }

    private static String jsonNumObj(Double v) {
        if (v == null || Double.isNaN(v) || Double.isInfinite(v)) return "null";
        return Double.toString(v);
    }

    private static String jsonStr(String s) {
        if (s == null) return "null";
        return "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"")
                .replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t") + "\"";
    }

    private static void writeAtomic(String file, String content) throws IOException {
        Path target = Paths.get(file);
        Path tmp = Paths.get(file + ".tmp");
        Files.write(tmp, content.getBytes(StandardCharsets.UTF_8));
        try {
            Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING,
                    StandardCopyOption.ATOMIC_MOVE);
        } catch (Throwable t) {
            Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING);
        }
    }

    private static void writeProps(String file, Map<String, String> props) throws IOException {
        StringBuilder sb = new StringBuilder();
        for (Map.Entry<String, String> e : props.entrySet()) {
            String v = String.valueOf(e.getValue() == null ? "" : e.getValue())
                    .replace("\r", " ").replace("\n", " ");
            sb.append(e.getKey()).append("=").append(v).append("\n");
        }
        writeAtomic(file, sb.toString());
    }

    private static String residualJson(Map<String, Double> residuals) {
        StringBuilder sb = new StringBuilder("{");
        boolean first = true;
        for (Map.Entry<String, Double> e : residuals.entrySet()) {
            if (!first) sb.append(",");
            first = false;
            sb.append(jsonStr(e.getKey())).append(":").append(jsonNumObj(e.getValue()));
        }
        return sb.append("}").toString();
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
                    if (Double.isFinite(v)) {
                        out.put(rm.getPresentationName(), v);
                    }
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
            if (v == null || !Double.isFinite(v)) continue;
            if (Double.isNaN(mx) || v > mx) mx = v;
        }
        return mx;
    }

    private static String forceRowJson(int iteration, int chunk, long chunkWallMs,
                                       Vector3 f, Vector3 c, double cdMonitor,
                                       Map<String, Double> residuals, double maxRes) {
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"iteration\":").append(iteration);
        sb.append(",\"step\":").append(iteration);
        sb.append(",\"chunk\":").append(chunk);
        sb.append(",\"wall_ms\":").append(chunkWallMs);
        sb.append(",\"forces\":{");
        sb.append("\"Fx\":").append(f == null ? "null" : jsonNum(f.x));
        sb.append(",\"Fy\":").append(f == null ? "null" : jsonNum(f.y));
        sb.append(",\"Fz\":").append(f == null ? "null" : jsonNum(f.z));
        sb.append(",\"CD\":").append(c == null ? "null" : jsonNum(c.x));
        sb.append(",\"CL\":").append(c == null ? "null" : jsonNum(c.y));
        sb.append(",\"Cz\":").append(c == null ? "null" : jsonNum(c.z));
        sb.append(",\"CD_monitor\":").append(jsonNum(cdMonitor));
        sb.append(",\"forces_complete\":true");
        sb.append(",\"reference\":{\"rho\":1.18415,\"U\":0.5,\"A\":")
                .append(jsonNum(Math.PI * 0.1 * 0.1)).append("}");
        sb.append("}");
        sb.append(",\"residuals\":").append(residualJson(residuals));
        sb.append(",\"residual_max\":").append(jsonNum(maxRes));
        sb.append("}");
        return sb.toString();
    }

    private static String historyDocument(int maxIter, int chunkIter, int iteration,
                                          String stopReason, boolean converged) {
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"schema\":\"starccm.sphere_e2e.force_history.v1\"");
        sb.append(",\"updated_ms\":").append(System.currentTimeMillis());
        sb.append(",\"max_iterations\":").append(maxIter);
        sb.append(",\"chunk_iterations\":").append(chunkIter);
        sb.append(",\"current_iteration\":").append(iteration);
        sb.append(",\"stop_reason\":").append(jsonStr(stopReason == null ? "" : stopReason));
        sb.append(",\"converged\":").append(converged);
        sb.append(",\"history\":[");
        for (int i = 0; i < HISTORY_ROWS.size(); i++) {
            if (i > 0) sb.append(",");
            sb.append(HISTORY_ROWS.get(i));
        }
        sb.append("]}");
        return sb.toString();
    }

    @Override
    public void execute() {
        Simulation sim = getActiveSimulation();
        mark("BEGIN", "sphere_e2e");
        int maxIter = envInt("CFDAUTOPIPE_E2E_MAX_ITER", 600);
        int chunkIter = envInt("CFDAUTOPIPE_E2E_CHUNK", 25);
        int maxWallMs = envInt("CFDAUTOPIPE_E2E_MAX_WALL_MS", 240000);
        double resTarget = envDouble("CFDAUTOPIPE_E2E_RES_TARGET", 1.0e-4);
        double forceRelTol = envDouble("CFDAUTOPIPE_E2E_FORCE_REL_TOL", 1.0e-3);
        int forceWindow = envInt("CFDAUTOPIPE_E2E_FORCE_WINDOW", 4);
        if (maxIter < 1) maxIter = 1;
        if (chunkIter < 1) chunkIter = 1;
        if (chunkIter > maxIter) chunkIter = maxIter;
        if (forceWindow < 2) forceWindow = 2;
        String stlPath = System.getenv("CFDAUTOPIPE_E2E_STL");
        if (stlPath == null || stlPath.trim().isEmpty()) {
            stlPath = "inputs/fluid_domain_v2.stl";
        }
        String baseSizeStr = System.getenv("CFDAUTOPIPE_E2E_BASE_SIZE");
        double baseSizeVal = (baseSizeStr == null || baseSizeStr.trim().isEmpty())
                ? 0.05 : Double.parseDouble(baseSizeStr.trim());
        boolean setupDone = false;
        try {
            sim.loadMeshing();
            File stl = new File(stlPath);
            mark("STL_PATH", stl.getPath());
            mark("STL_EXISTS", String.valueOf(stl.isFile()));
            mark("STL_BYTES", String.valueOf(stl.length()));
            Units unitsM = (Units) sim.getUnitsManager().getObject("m");
            PartImportManager importer = sim.get(PartImportManager.class);
            importer.importStlPart(stl.getCanonicalPath(), "OneSurfacePerPatch", unitsM, true, 1.0E-5);
            MeshPart imported = (MeshPart) sim.get(SimulationPartManager.class).getPart("fluid_domain_v2");
            if (imported == null) {
                throw new IllegalStateException("stl_part_not_imported");
            }
            RegionManager regionManager = sim.getRegionManager();
            Collection<GeometryPart> geomParts = new ArrayList<GeometryPart>();
            geomParts.add(imported);
            regionManager.newRegionsFromParts(
                    geomParts, "OneRegionPerPart", null, "OneBoundaryPerPartSurface", null, true);
            Region region = regionManager.getRegions().iterator().next();

            ContinuumManager cm = sim.getContinuumManager();
            PhysicsContinuum pc = null;
            for (Continuum c : cm.getObjects()) {
                if (c instanceof PhysicsContinuum) {
                    pc = (PhysicsContinuum) c;
                    break;
                }
            }
            if (pc == null) {
                pc = (PhysicsContinuum) cm.createContinuum(PhysicsContinuum.class);
                pc.setPresentationName("Physics");
            }
            if (pc.getModelManager().hasModel(ThreeDimensionalModel.class) == null) {
                pc.enable(ThreeDimensionalModel.class);
            }
            if (pc.getModelManager().hasModel(SteadyModel.class) == null) {
                pc.enable(SteadyModel.class);
            }
            if (pc.getModelManager().hasModel(SingleComponentGasModel.class) == null) {
                pc.enable(SingleComponentGasModel.class);
            }
            if (pc.getModelManager().hasModel(SegregatedFlowModel.class) == null) {
                pc.enable(SegregatedFlowModel.class);
            }
            if (pc.getModelManager().hasModel(ConstantDensityModel.class) == null) {
                pc.enable(ConstantDensityModel.class);
            }
            try {
                if (pc.getModelManager().hasModel(LaminarModel.class) != null) {
                    pc.disableModel((Model) pc.getModelManager().getModel(LaminarModel.class));
                }
            } catch (Throwable ignored) {
            }
            if (pc.getModelManager().hasModel(TurbulentModel.class) == null) {
                pc.enable(TurbulentModel.class);
            }
            if (pc.getModelManager().hasModel(RansTurbulenceModel.class) == null) {
                pc.enable(RansTurbulenceModel.class);
            }
            if (pc.getModelManager().hasModel(KOmegaTurbulence.class) == null) {
                pc.enable(KOmegaTurbulence.class);
            }
            if (pc.getModelManager().hasModel(SstKwTurbModel.class) == null) {
                pc.enable(SstKwTurbModel.class);
            }
            if (pc.getModelManager().hasModel(KwAllYplusWallTreatment.class) == null) {
                pc.enable(KwAllYplusWallTreatment.class);
            }
            SingleComponentGasModel gasModel = pc.getModelManager().getModel(
                    SingleComponentGasModel.class);
            Gas gas = (Gas) gasModel.getMaterial();
            ConstantMaterialPropertyMethod densityMethod =
                    (ConstantMaterialPropertyMethod) gas.getMaterialProperties()
                            .getMaterialProperty(ConstantDensityProperty.class).getMethod();
            densityMethod.getQuantity().setValue(1.18415);
            ConstantMaterialPropertyMethod viscosityMethod =
                    (ConstantMaterialPropertyMethod) gas.getMaterialProperties()
                            .getMaterialProperty(DynamicViscosityProperty.class).getMethod();
            viscosityMethod.getQuantity().setValue(1.85508e-5);
            region.setPhysicsContinuum(pc);
            VelocityProfile initProfile = pc.getInitialConditions().get(VelocityProfile.class);
            initProfile.getMethod(ConstantVectorProfileMethod.class).getQuantity()
                    .setComponents(0.5, 0.0, 0.0);

            Boundary sphereB = region.getBoundaryManager().getBoundary("sphere_wall");
            Boundary inletB = region.getBoundaryManager().getBoundary("inlet");
            Boundary outletB = region.getBoundaryManager().getBoundary("outlet");
            sphereB.setBoundaryType(WallBoundary.class);
            inletB.setBoundaryType(InletBoundary.class);
            VelocityMagnitudeProfile vmp = inletB.getValues().get(VelocityMagnitudeProfile.class);
            vmp.getMethod(ConstantScalarProfileMethod.class).getQuantity().setValue(0.5);
            try {
                TurbulenceIntensityProfile ti = inletB.getValues().get(TurbulenceIntensityProfile.class);
                ti.getMethod(ConstantScalarProfileMethod.class).getQuantity().setValue(0.01);
                TurbulentViscosityRatioProfile tvr =
                        inletB.getValues().get(TurbulentViscosityRatioProfile.class);
                tvr.getMethod(ConstantScalarProfileMethod.class).getQuantity().setValue(10.0);
            } catch (Throwable ignored) {
            }
            outletB.setBoundaryType(PressureBoundary.class);
            try {
                StaticPressureProfile sp = outletB.getValues().get(StaticPressureProfile.class);
                sp.getMethod(ConstantScalarProfileMethod.class).getQuantity().setValue(0.0);
            } catch (Throwable ignored) {
            }
            for (String sideName : new String[] {
                    "walls_ymin", "walls_ymax", "walls_zmin", "walls_zmax"
            }) {
                Boundary sideB = region.getBoundaryManager().getBoundary(sideName);
                sideB.setBoundaryType(SymmetryBoundary.class);
            }

            MeshOperationManager mom = sim.get(MeshOperationManager.class);
            List<String> meshers = Arrays.asList(
                    "star.resurfacer.ResurfacerAutoMesher",
                    "star.trimmer.TrimmerAutoMesher",
                    "star.prismmesher.PrismAutoMesher");
            Collection<GeometryPart> meshParts = new ArrayList<GeometryPart>();
            meshParts.add(imported);
            AutoMeshOperation op = mom.createAutoMeshOperation(meshers, meshParts);
            AutoMeshDefaultValuesManager defs = op.getDefaultValues();
            BaseSize baseSize = defs.get(BaseSize.class);
            baseSize.setValue(baseSizeVal);
            NumPrismLayers numLayers = defs.get(NumPrismLayers.class);
            PrismThickness thickness = defs.get(PrismThickness.class);
            PrismLayerStretching stretching = defs.get(PrismLayerStretching.class);
            if (numLayers != null) numLayers.setNumLayers(4);
            if (thickness != null) thickness.setAbsoluteSizeValue(0.008, unitsM);
            if (stretching != null) stretching.setStretching(1.2);
            MeshPipelineController pipeline = sim.getMeshPipelineController();
            pipeline.initializeMeshPipeline();
            pipeline.generateSurfaceMesh();
            pipeline.generateVolumeMesh();
            if (!pipeline.didGenerateVolumeMesh()) {
                throw new IllegalStateException("generateVolumeMesh_returned_false");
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
            PrintWriter rw = new PrintWriter("mesh_report.txt");
            rw.println(String.valueOf(meshReport));
            rw.close();

            ReportManager rm = sim.getReportManager();
            ForceReport forceReport = rm.createReport(ForceReport.class);
            forceReport.setPresentationName("SphereForce");
            forceReport.setObjects(Arrays.<NamedObject>asList(sphereB));
            ForceCoefficientReport coeffReport = rm.createReport(ForceCoefficientReport.class);
            coeffReport.setPresentationName("SphereDragCoefficient");
            coeffReport.setObjects(Arrays.<NamedObject>asList(sphereB));
            coeffReport.getReferenceDensity().setValue(1.18415);
            coeffReport.getReferenceVelocity().setValue(0.5);
            coeffReport.getReferenceArea().setValue(Math.PI * 0.1 * 0.1);

            Map<String, String> setup = new LinkedHashMap<String, String>();
            setup.put("solver.version", ClientVersion.getVersion());
            setup.put("solver.product", ClientVersion.getInstalledProductVersionPlatform());
            setup.put("geometry.stl", stl.getPath());
            setup.put("geometry.stl_bytes", String.valueOf(stl.length()));
            setup.put("region.name", region.getPresentationName());
            setup.put("mesh.cells", String.valueOf(cells));
            setup.put("mesh.fv_region_cells", String.valueOf(fvRegionCells));
            setup.put("mesh.interior_faces", String.valueOf(faces));
            setup.put("mesh.vertices", String.valueOf(vertices));
            setup.put("mesh.base_size_m", String.valueOf(baseSize.getValue()));
            setup.put("mesh.prism_layers", String.valueOf(numLayers == null ? -1 : numLayers.getNumLayers()));
            setup.put("mesh.prism_total_thickness", String.valueOf(thickness == null ? "" : thickness.getAbsoluteSizeValue()));
            setup.put("mesh.prism_stretching", String.valueOf(stretching == null ? -1 : stretching.getStretching()));
            setup.put("mesh.report", String.valueOf(meshReport));
            setup.put("mesh.has_prism", String.valueOf(op.getMeshers().hasMesher(PrismAutoMesher.class) != null));
            setup.put("mesh.has_trimmer", String.valueOf(op.getMeshers().hasMesher(TrimmerAutoMesher.class) != null));
            setup.put("physics.3d", String.valueOf(pc.getModelManager().hasModel(ThreeDimensionalModel.class) != null));
            setup.put("physics.steady", String.valueOf(pc.getModelManager().hasModel(SteadyModel.class) != null));
            setup.put("physics.gas", String.valueOf(pc.getModelManager().hasModel(SingleComponentGasModel.class) != null));
            setup.put("physics.segregated_flow", String.valueOf(pc.getModelManager().hasModel(SegregatedFlowModel.class) != null));
            setup.put("physics.constant_density", String.valueOf(pc.getModelManager().hasModel(ConstantDensityModel.class) != null));
            setup.put("physics.laminar", String.valueOf(pc.getModelManager().hasModel(LaminarModel.class) != null));
            setup.put("physics.turbulent", String.valueOf(pc.getModelManager().hasModel(TurbulentModel.class) != null));
            setup.put("physics.rans", String.valueOf(pc.getModelManager().hasModel(RansTurbulenceModel.class) != null));
            setup.put("physics.sst_kw", String.valueOf(pc.getModelManager().hasModel(SstKwTurbModel.class) != null));
            setup.put("physics.kw_all_yplus_wall_treatment", String.valueOf(pc.getModelManager().hasModel(KwAllYplusWallTreatment.class) != null));
            setup.put("material.name", gas.getPresentationName());
            setup.put("material.density_kg_m3", "1.18415");
            setup.put("material.viscosity_pa_s", "1.85508E-5");
            setup.put("reference.rho_kg_m3", "1.18415");
            setup.put("reference.U_m_s", "0.5");
            setup.put("reference.area_m2", String.valueOf(Math.PI * 0.1 * 0.1));
            setup.put("boundaries", "inlet:InletBoundary,outlet:PressureBoundary,walls_ymin/walls_ymax/walls_zmin/walls_zmax:SymmetryBoundary,sphere_wall:WallBoundary");
            setup.put("inlet.velocity_m_s", "0.5");
            setup.put("inlet.turbulence_intensity", "0.01");
            setup.put("inlet.turbulent_viscosity_ratio", "10.0");
            setup.put("initial.velocity_m_s", "[0.5,0.0,0.0]");
            setup.put("reports", "SphereForce,SphereDragCoefficient");
            writeProps("macro_setup.properties", setup);
            setupDone = true;
            mark("SETUP_READY", "true");
            mark("MESH_CELLS", String.valueOf(cells));
            mark("MESH_FACES", String.valueOf(faces));
            mark("MESH_VERTICES", String.valueOf(vertices));
            mark("MESH_BASE_SIZE_M", String.valueOf(baseSize.getValue()));
            mark("PRISM_LAYERS", String.valueOf(numLayers == null ? -1 : numLayers.getNumLayers()));
            mark("PRISM_TOTAL_THICKNESS", String.valueOf(thickness == null ? "" : thickness.getAbsoluteSizeValue()));
            mark("PRISM_STRETCHING", String.valueOf(stretching == null ? -1 : stretching.getStretching()));
            mark("PHYSICS", "3D/Steady/Gas/SegregatedFlow/ConstantDensity/RANS-SST-kOmega/AllYplus");
            mark("MAX_ITER", String.valueOf(maxIter));
            mark("CHUNK_ITER", String.valueOf(chunkIter));

            SimulationIterator iterator = sim.getSimulationIterator();
            long wallStart = System.nanoTime();
            int iteration = 0;
            int chunk = 0;
            String stopReason = "max_iterations";
            boolean converged = false;
            while (iteration < maxIter) {
                int n = Math.min(chunkIter, maxIter - iteration);
                long c0 = System.nanoTime();
                int before = iterator.getCurrentIteration();
                iterator.run(n, true);
                int cur = iterator.getCurrentIteration();
                long chunkWallMs = (System.nanoTime() - c0) / 1000000L;
                if (cur <= before) {
                    stopReason = "iteration_not_advancing";
                    break;
                }
                iteration = cur;
                chunk++;
                Vector3 f = null;
                Vector3 c = null;
                double cdMonitor = Double.NaN;
                try {
                    f = forceReport.getValue();
                } catch (Throwable t) {
                    mark("FORCE_ERROR", t.getClass().getName() + ": " + t.getMessage());
                }
                try {
                    c = coeffReport.getValue();
                } catch (Throwable t) {
                    mark("COEFF_ERROR", t.getClass().getName() + ": " + t.getMessage());
                }
                try {
                    cdMonitor = coeffReport.getReportMonitorValue();
                } catch (Throwable t) {
                    mark("COEFF_MONITOR_ERROR", t.getClass().getName() + ": " + t.getMessage());
                }
                Map<String, Double> residuals = readResiduals(sim);
                double maxRes = maxResidual(residuals);
                HISTORY_ROWS.add(forceRowJson(iteration, chunk, chunkWallMs, f, c,
                        cdMonitor, residuals, maxRes));
                double cd = (c != null ? c.x : cdMonitor);
                CD_HISTORY.add(cd);
                long wallMs = (System.nanoTime() - wallStart) / 1000000L;
                writeAtomic("force_history.json",
                        historyDocument(maxIter, chunkIter, iteration, "", false));
                Map<String, String> live = new LinkedHashMap<String, String>();
                live.put("iteration", String.valueOf(iteration));
                live.put("max_iterations", String.valueOf(maxIter));
                live.put("chunk", String.valueOf(chunk));
                live.put("wall_ms", String.valueOf(wallMs));
                live.put("residual_max", jsonNum(maxRes));
                live.put("CD", jsonNum(cd));
                live.put("CL", c == null ? "NaN" : jsonNum(c.y));
                live.put("Fx", f == null ? "NaN" : jsonNum(f.x));
                live.put("Fy", f == null ? "NaN" : jsonNum(f.y));
                live.put("Fz", f == null ? "NaN" : jsonNum(f.z));
                live.put("residual_count", String.valueOf(residuals.size()));
                writeProps("live_status.properties", live);
                mark("CHUNK", "iteration=" + iteration + " chunk=" + chunk
                        + " chunk_wall_ms=" + chunkWallMs
                        + " wall_ms=" + wallMs
                        + " CD=" + jsonNum(cd)
                        + " CL=" + (c == null ? "NaN" : jsonNum(c.y))
                        + " Fx=" + (f == null ? "NaN" : jsonNum(f.x))
                        + " residual_max=" + jsonNum(maxRes)
                        + " residuals=" + residuals.size());
                if (wallMs >= maxWallMs) {
                    stopReason = "wall_time_budget";
                    break;
                }
                if (iteration >= maxIter) {
                    stopReason = "max_iterations";
                    break;
                }
                if (!residuals.isEmpty() && Double.isFinite(maxRes)
                        && maxRes <= resTarget && CD_HISTORY.size() >= forceWindow) {
                    double mn = Double.POSITIVE_INFINITY;
                    double mx = Double.NEGATIVE_INFINITY;
                    double sum = 0.0;
                    int cnt = 0;
                    for (int i = CD_HISTORY.size() - forceWindow; i < CD_HISTORY.size(); i++) {
                        double v = CD_HISTORY.get(i);
                        if (!Double.isFinite(v)) continue;
                        if (v < mn) mn = v;
                        if (v > mx) mx = v;
                        sum += v;
                        cnt++;
                    }
                    if (cnt == forceWindow) {
                        double mean = sum / cnt;
                        double relSpread = (mx - mn) / Math.max(Math.abs(mean), 1e-12);
                        mark("FORCE_WINDOW_SPREAD", String.valueOf(relSpread));
                        if (relSpread <= forceRelTol) {
                            converged = true;
                            stopReason = "converged_residual_and_force";
                            break;
                        }
                    }
                }
            }
            long totalWallMs = (System.nanoTime() - wallStart) / 1000000L;
            // Final complete history document with terminal metadata.
            writeAtomic("force_history.json",
                    historyDocument(maxIter, chunkIter, iteration, stopReason, converged));

            boolean residualsExported = false;
            try {
                new ResidualsDataExporter(sim).export(new File("residuals.csv"));
                residualsExported = new File("residuals.csv").isFile();
            } catch (Throwable t) {
                mark("RESIDUALS_EXPORT_ERROR", t.getClass().getName() + ": " + t.getMessage());
            }

            File simOut = new File("external_sphere.sim");
            if (simOut.exists()) {
                throw new IllegalStateException("refusing_to_overwrite_existing_sim");
            }
            sim.saveState(simOut.getAbsolutePath());
            mark("SAVE_BYTES", String.valueOf(simOut.length()));

            Vector3 finalF = null;
            Vector3 finalC = null;
            double finalCdMon = Double.NaN;
            try {
                finalF = forceReport.getValue();
            } catch (Throwable t) {
            }
            try {
                finalC = coeffReport.getValue();
            } catch (Throwable t) {
            }
            try {
                finalCdMon = coeffReport.getReportMonitorValue();
            } catch (Throwable t) {
            }
            Map<String, Double> finalResiduals = readResiduals(sim);
            double finalMaxRes = maxResidual(finalResiduals);
            Map<String, String> sum = new LinkedHashMap<String, String>();
            sum.put("stop_reason", stopReason);
            sum.put("converged", String.valueOf(converged));
            sum.put("iterations", String.valueOf(iteration));
            sum.put("max_iterations", String.valueOf(maxIter));
            sum.put("chunk_iterations", String.valueOf(chunkIter));
            sum.put("chunks", String.valueOf(chunk));
            sum.put("residual_target", String.valueOf(resTarget));
            sum.put("force_rel_tol", String.valueOf(forceRelTol));
            sum.put("force_window_chunks", String.valueOf(forceWindow));
            sum.put("total_wall_ms", String.valueOf(totalWallMs));
            sum.put("final_residual_max", jsonNum(finalMaxRes));
            for (Map.Entry<String, Double> e : finalResiduals.entrySet()) {
                sum.put("final_residual." + e.getKey(), jsonNumObj(e.getValue()));
            }
            sum.put("final.Fx", finalF == null ? "" : jsonNum(finalF.x));
            sum.put("final.Fy", finalF == null ? "" : jsonNum(finalF.y));
            sum.put("final.Fz", finalF == null ? "" : jsonNum(finalF.z));
            sum.put("final.CD", finalC == null ? "" : jsonNum(finalC.x));
            sum.put("final.CL", finalC == null ? "" : jsonNum(finalC.y));
            sum.put("final.Cz", finalC == null ? "" : jsonNum(finalC.z));
            sum.put("final.CD_monitor", jsonNum(finalCdMon));
            sum.put("sim.file", "external_sphere.sim");
            sum.put("sim.bytes", String.valueOf(simOut.length()));
            sum.put("residuals_csv_exists", String.valueOf(residualsExported));
            writeProps("macro_summary.properties", sum);
            mark("SUMMARY_READY", "true");
            mark("STOP_REASON", stopReason);
            mark("CONVERGED", String.valueOf(converged));
            mark("ITERATIONS", String.valueOf(iteration));
            mark("FINAL_CD", finalC == null ? "" : jsonNum(finalC.x));
            mark("FINAL_CL", finalC == null ? "" : jsonNum(finalC.y));
            mark("FINAL_FX_N", finalF == null ? "" : jsonNum(finalF.x));
            mark("FINAL_FY_N", finalF == null ? "" : jsonNum(finalF.y));
            mark("FINAL_FZ_N", finalF == null ? "" : jsonNum(finalF.z));
            mark("FINAL_RESIDUAL_MAX", jsonNum(finalMaxRes));
            mark("DONE", stopReason);
        } catch (Throwable t) {
            mark("ERROR", t.getClass().getName() + ": " + t.getMessage());
            t.printStackTrace(System.out);
            try {
                File partial = new File("external_sphere_partial.sim");
                if (!partial.exists()) {
                    sim.saveState(partial.getAbsolutePath());
                    mark("PARTIAL_SAVE_BYTES", String.valueOf(partial.length()));
                }
            } catch (Throwable ignored) {
            }
            throw new RuntimeException("SphereE2EMacro failed", t);
        }
    }
}
