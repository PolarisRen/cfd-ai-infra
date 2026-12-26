import java.io.File;
import java.io.PrintWriter;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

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
 * Reopen external_sphere.sim in a new server and read back mesh, physics,
 * boundaries, prism settings and final force/coefficient report values.
 * Writes readback_summary.properties; never modifies the .sim.
 */
public class SphereReadbackMacro extends StarMacro {
    private static void mark(String key, String value) {
        System.out.println("CFDAUTOPIPE_E2E_RB_" + key + "=" + value);
    }

    private static String fmt(double v) {
        return (Double.isNaN(v) || Double.isInfinite(v)) ? "" : Double.toString(v);
    }

    @Override
    public void execute() {
        mark("BEGIN", "sphere_readback");
        Simulation sim = null;
        try {
            File simFile = new File("external_sphere.sim");
            mark("SIM_EXISTS", String.valueOf(simFile.isFile()));
            mark("SIM_BYTES", String.valueOf(simFile.length()));
            sim = new Simulation(simFile.getCanonicalPath());
            mark("REOPENED_IN_NEW_SERVER", "true");
            mark("SIM_NAME", sim.getPresentationName());
            mark("STAR_VERSION", String.valueOf(sim.getStarVersion()));
            Region region = sim.getRegionManager().getRegions().iterator().next();
            Map<String, String> out = new LinkedHashMap<String, String>();
            out.put("sim.name", sim.getPresentationName());
            out.put("sim.bytes", String.valueOf(simFile.length()));
            out.put("region.name", region.getPresentationName());
            out.put("regions", String.valueOf(sim.getRegionManager().getRegions().size()));
            StringBuilder bounds = new StringBuilder();
            for (Boundary b : region.getBoundaryManager().getBoundaries()) {
                if (bounds.length() > 0) bounds.append(",");
                bounds.append(b.getPresentationName()).append(":")
                        .append(b.getBoundaryType().getClass().getSimpleName());
            }
            out.put("boundaries", bounds.toString());
            mark("BOUNDARIES", bounds.toString());
            Boundary inlet = region.getBoundaryManager().getBoundary("inlet");
            VelocityMagnitudeProfile vmp = inlet.getValues().get(VelocityMagnitudeProfile.class);
            double inletU = vmp.getMethod(ConstantScalarProfileMethod.class).getQuantity().getValue();
            out.put("inlet.velocity_m_s", fmt(inletU));
            mark("INLET_VELOCITY_M_S", fmt(inletU));

            PhysicsContinuum pc = null;
            for (Continuum c : sim.getContinuumManager().getObjects()) {
                if (c instanceof PhysicsContinuum) {
                    pc = (PhysicsContinuum) c;
                    break;
                }
            }
            if (pc == null) {
                throw new IllegalStateException("no_physics_continuum_in_saved_sim");
            }
            out.put("physics.3d", String.valueOf(pc.getModelManager().hasModel(ThreeDimensionalModel.class) != null));
            out.put("physics.steady", String.valueOf(pc.getModelManager().hasModel(SteadyModel.class) != null));
            out.put("physics.gas", String.valueOf(pc.getModelManager().hasModel(SingleComponentGasModel.class) != null));
            out.put("physics.segregated_flow", String.valueOf(pc.getModelManager().hasModel(SegregatedFlowModel.class) != null));
            out.put("physics.constant_density", String.valueOf(pc.getModelManager().hasModel(ConstantDensityModel.class) != null));
            out.put("physics.laminar", String.valueOf(pc.getModelManager().hasModel(LaminarModel.class) != null));
            out.put("physics.turbulent", String.valueOf(pc.getModelManager().hasModel(TurbulentModel.class) != null));
            out.put("physics.rans", String.valueOf(pc.getModelManager().hasModel(RansTurbulenceModel.class) != null));
            out.put("physics.sst_kw", String.valueOf(pc.getModelManager().hasModel(SstKwTurbModel.class) != null));
            out.put("physics.kw_all_yplus_wall_treatment", String.valueOf(pc.getModelManager().hasModel(KwAllYplusWallTreatment.class) != null));
            SingleComponentGasModel gasModel = pc.getModelManager().getModel(SingleComponentGasModel.class);
            Gas gas = (Gas) gasModel.getMaterial();
            ConstantMaterialPropertyMethod dm = (ConstantMaterialPropertyMethod) gas.getMaterialProperties()
                    .getMaterialProperty(ConstantDensityProperty.class).getMethod();
            ConstantMaterialPropertyMethod vm = (ConstantMaterialPropertyMethod) gas.getMaterialProperties()
                    .getMaterialProperty(DynamicViscosityProperty.class).getMethod();
            out.put("material.name", gas.getPresentationName());
            out.put("material.density_kg_m3", fmt(dm.getQuantity().getValue()));
            out.put("material.viscosity_pa_s", fmt(vm.getQuantity().getValue()));
            mark("PHYSICS", "3D=" + out.get("physics.3d") + ",Steady=" + out.get("physics.steady")
                    + ",Gas=" + out.get("physics.gas") + ",Segregated=" + out.get("physics.segregated_flow")
                    + ",ConstantDensity=" + out.get("physics.constant_density")
                    + ",Laminar=" + out.get("physics.laminar")
                    + ",Turbulent=" + out.get("physics.turbulent") + ",Rans=" + out.get("physics.rans")
                    + ",SstKw=" + out.get("physics.sst_kw")
                    + ",KwAllYplusWallTreatment=" + out.get("physics.kw_all_yplus_wall_treatment"));

            FvRepresentation fv = (FvRepresentation)
                    sim.getRepresentationManager().getDefaultFvRepresentation();
            out.put("mesh.cells", String.valueOf(fv.getCellCount()));
            out.put("mesh.interior_faces", String.valueOf(fv.getInteriorFaceCount()));
            out.put("mesh.vertices", String.valueOf(fv.getVertexCount()));
            FvRegion fvRegion = fv.getFvRegionManager().getFvRegion(region);
            out.put("mesh.fv_region_cells", String.valueOf(fvRegion == null ? -1L : fvRegion.getCellCount()));
            List<Region> regions = new ArrayList<Region>();
            regions.add(region);
            out.put("mesh.report", String.valueOf(fv.generateMeshReport(regions)));
            mark("MESH_CELLS", out.get("mesh.cells"));
            mark("MESH_FACES", out.get("mesh.interior_faces"));
            mark("MESH_VERTICES", out.get("mesh.vertices"));
            mark("MESH_REPORT", out.get("mesh.report"));

            MeshOperationManager mom = sim.get(MeshOperationManager.class);
            Collection<MeshOperation> ops = mom.getObjects();
            for (MeshOperation opObj : ops) {
                if (!(opObj instanceof AutoMeshOperation)) continue;
                AutoMeshOperation op = (AutoMeshOperation) opObj;
                AutoMeshDefaultValuesManager defs = op.getDefaultValues();
                BaseSize baseSize = defs.get(BaseSize.class);
                NumPrismLayers layers = defs.get(NumPrismLayers.class);
                PrismThickness thickness = defs.get(PrismThickness.class);
                PrismLayerStretching stretching = defs.get(PrismLayerStretching.class);
                out.put("mesh.has_prism", String.valueOf(op.getMeshers().hasMesher(PrismAutoMesher.class) != null));
                out.put("mesh.has_trimmer", String.valueOf(op.getMeshers().hasMesher(TrimmerAutoMesher.class) != null));
                out.put("mesh.base_size_m", fmt(baseSize.getValue()));
                out.put("mesh.prism_layers", layers == null ? "" : String.valueOf(layers.getNumLayers()));
                out.put("mesh.prism_total_thickness", thickness == null ? "" : String.valueOf(thickness.getAbsoluteSizeValue()));
                out.put("mesh.prism_stretching", stretching == null ? "" : String.valueOf(stretching.getStretching()));
            }
            mark("PRISM", "layers=" + out.get("mesh.prism_layers") + ",total=" + out.get("mesh.prism_total_thickness")
                    + ",stretching=" + out.get("mesh.prism_stretching") + ",base=" + out.get("mesh.base_size_m"));

            out.put("iteration", String.valueOf(sim.getSimulationIterator().getCurrentIteration()));
            mark("ITERATION", out.get("iteration"));

            ReportManager rm = sim.getReportManager();
            try {
                Object frObj = rm.getReport("SphereForce");
                if (frObj instanceof ForceReport) {
                    Vector3 f = ((ForceReport) frObj).getValue();
                    out.put("final.Fx", fmt(f.x));
                    out.put("final.Fy", fmt(f.y));
                    out.put("final.Fz", fmt(f.z));
                    mark("FORCE_XYZ_N", fmt(f.x) + "," + fmt(f.y) + "," + fmt(f.z));
                }
            } catch (Throwable t) {
                mark("FORCE_ERROR", t.getClass().getName() + ": " + t.getMessage());
            }
            try {
                Object crObj = rm.getReport("SphereDragCoefficient");
                if (crObj instanceof ForceCoefficientReport) {
                    ForceCoefficientReport cr = (ForceCoefficientReport) crObj;
                    Vector3 c = cr.getValue();
                    double mon = cr.getReportMonitorValue();
                    out.put("final.CD", fmt(c.x));
                    out.put("final.CL", fmt(c.y));
                    out.put("final.Cz", fmt(c.z));
                    out.put("final.CD_monitor", fmt(mon));
                    mark("COEFF", "CD=" + fmt(c.x) + ",CL=" + fmt(c.y) + ",Cz=" + fmt(c.z)
                            + ",CD_monitor=" + fmt(mon));
                }
            } catch (Throwable t) {
                mark("COEFF_ERROR", t.getClass().getName() + ": " + t.getMessage());
            }
            out.put("readback_ok", "true");
            PrintWriter w = new PrintWriter("readback_summary.properties", "UTF-8");
            for (Map.Entry<String, String> e : out.entrySet()) {
                w.println(e.getKey() + "=" + String.valueOf(e.getValue()).replace("\r", " ").replace("\n", " "));
            }
            w.close();
            mark("SUMMARY_READY", "true");
            mark("DONE", "true");
        } catch (Throwable t) {
            mark("ERROR", t.getClass().getName() + ": " + t.getMessage());
            t.printStackTrace(System.out);
            throw new RuntimeException("SphereReadbackMacro failed", t);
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
