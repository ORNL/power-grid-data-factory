# Base-case solve diagnostics.
# usage: debug_basecase.jl <mode> <case_path> <out_prefix> [max_iter] [load_scale]
#   load_scale (raw mode only): uniform multiplier on every load's pd/qd (default 1.0)
#   mode = raw      : PowerModels.parse_file(.m) -> DC OPF, AC PF (NLsolve), AC OPF
#   mode = pipeline : pipeline case JSON -> to_powermodels_data -> AC OPF (same path as campaigns)
using JSON3
using Ipopt
using PowerModels

include(joinpath(@__DIR__, "run_opf.jl"))

mode, case_path, out_prefix = ARGS[1], ARGS[2], ARGS[3]
max_iter = length(ARGS) >= 4 ? parse(Int, ARGS[4]) : 3000
load_scale = length(ARGS) >= 5 ? parse(Float64, ARGS[5]) : 1.0
PowerModels.silence()

function ipopt(log_path; print_level = 5)
    attrs = Pair{String,Any}["print_level" => print_level, "tol" => 1e-8, "max_iter" => max_iter,
                             "output_file" => log_path, "file_print_level" => 5]
    ls = get(ENV, "IPOPT_LINEAR_SOLVER", "")
    !isempty(ls) && push!(attrs, "linear_solver" => ls)
    hsl = get(ENV, "IPOPT_HSL_LIBRARY", "")
    !isempty(hsl) && push!(attrs, "hsllib" => hsl)
    optimizer_with_attributes(Ipopt.Optimizer, attrs...)
end

function summarize(tag, data, res)
    s = Dict{String,Any}(
        "tag" => tag,
        "termination_status" => string(res["termination_status"]),
        "primal_status" => string(get(res, "primal_status", "")),
        "objective" => get(res, "objective", nothing),
        "solve_time" => get(res, "solve_time", nothing),
    )
    sol = get(res, "solution", Dict())
    if haskey(sol, "bus")
        vm = [b["vm"] for b in values(sol["bus"]) if haskey(b, "vm")]
        !isempty(vm) && (s["vm_min"] = minimum(vm); s["vm_max"] = maximum(vm))
        va = [b["va"] for b in values(sol["bus"]) if haskey(b, "va")]
        !isempty(va) && (s["va_span_deg"] = rad2deg(maximum(va) - minimum(va)))
    end
    if haskey(sol, "gen")
        s["pg_total_mw"] = 100 * sum(g["pg"] for g in values(sol["gen"]))
        haskey(first(values(sol["gen"])), "qg") && (s["qg_total_mvar"] = 100 * sum(g["qg"] for g in values(sol["gen"])))
    end
    println("SUMMARY\t", JSON3.write(sanitize_json_value(s)))
    flush(stdout)
    return s
end

results = Any[]
if mode == "raw"
    data = PowerModels.parse_file(case_path)
    println("parsed: buses=$(length(data["bus"])) gens=$(length(data["gen"])) branches=$(length(data["branch"])) loads=$(length(data["load"]))")
    println("connected components: ", sort(length.(PowerModels.calc_connected_components(data)), rev = true))
    if load_scale != 1.0
        for l in values(data["load"])
            l["pd"] *= load_scale; l["qd"] *= load_scale
        end
        println("load_scale=$load_scale applied to $(length(data["load"])) loads")
    end
    flush(stdout)

    t = @elapsed r = solve_dc_opf(data, ipopt("$(out_prefix)_dcopf.ipopt.log"; print_level = 3))
    push!(results, summarize("raw_dc_opf", data, r)); println("dc opf wall ", t)

    try
        t = @elapsed r = compute_ac_pf(data)
        push!(results, summarize("raw_ac_pf_nlsolve", data, r)); println("ac pf wall ", t)
    catch err
        println("ac pf exception: ", sprint(showerror, err))
    end

    t = @elapsed r = solve_ac_opf(data, ipopt("$(out_prefix)_acopf.ipopt.log"))
    push!(results, summarize("raw_ac_opf", data, r)); println("ac opf wall ", t)
elseif mode in ("pipeline", "pipeline_dc")
    case_data = JSON3.read(read(case_path, String))
    data = to_powermodels_data(case_data)
    println("converted: buses=$(length(data["bus"])) gens=$(length(data["gen"])) branches=$(length(data["branch"])) loads=$(length(data["load"]))")
    flush(stdout)
    t = @elapsed r = solve_opf(data, DCPPowerModel, ipopt("$(out_prefix)_dcopf.ipopt.log"; print_level = 3))
    push!(results, summarize("pipeline_dc_opf", data, r)); println("dc opf wall ", t)
    if mode == "pipeline"
        t = @elapsed r = solve_opf(data, ACPPowerModel, ipopt("$(out_prefix)_acopf.ipopt.log"))
        push!(results, summarize("pipeline_ac_opf", data, r)); println("ac opf wall ", t)
    end
else
    error("unknown mode $mode")
end

open("$(out_prefix)_summary.json", "w") do io
    JSON3.write(io, sanitize_json_value(results))
end
