// Diagnostic companion for a frozen pe::circuit/C-ABI build. The acceptance
// checker uses public logic_state only. This probe additionally observes the
// native pending event queues; it does not modify queue/model state or budgets.
#define main tetris16_full_acceptance_main
#include "saved_tetris16_sim.cpp"
#undef main

#include <chrono>
#include <cstring>
#include <type_traits>

namespace
{
phy_engine::circult const& diagnostic_native_handle(phy_engine::phy_lab_wrapper::pe::circuit const& circuit)
{
    // This version's standard-layout wrapper declares its native void* handle
    // as the first data member. Observe its object representation without
    // changing the wrapper or bypassing the normal public load/clock path.
    // The report must be accompanied by the frozen header/DLL fingerprints.
    static_assert(std::is_standard_layout_v<phy_engine::phy_lab_wrapper::pe::circuit>);
    void* native{};
    std::memcpy(&native, &circuit, sizeof(native));
    if(!native) { throw std::runtime_error("diagnostic native handle is null"); }
    return *static_cast<phy_engine::circult const*>(native);
}

json queue_observation(phy_engine::circult const& native)
{
    json examples = json::array();
    for(auto const* node : native.digital_update_tables.tables)
    {
        json models = json::array();
        for(auto const* pin : node->pins)
        {
            auto const& name = pin->model->name;
            models.push_back(std::string(reinterpret_cast<char const*>(name.data()), name.size()));
        }
        examples.push_back({{"state_enum", static_cast<unsigned>(node->node_information.dn.state)}, {"model_names", models}});
        if(examples.size() == 8) { break; }
    }
    return {{"pending_nodes", native.digital_update_tables.tables.size()},
            {"deferred_states", native.digital_update_tables.deferred_states.size()},
            {"always_nodes", native.digital_update_tables.always_tables.size()},
            {"after_all_models", native.after_all_clk_digital_model.size()},
            {"examples", examples}};
}
}

int main(int argc, char** argv)
{
    try
    {
        if(argc != 5) { throw std::runtime_error("usage: diagnose_saved_events SAV ORACLE.jsonl PHASE_LIMIT REPORT.json"); }
        saved_tetris game(argv[1]);
        auto const& native = diagnostic_native_handle(game.circuit);
        std::ifstream oracle(argv[2]);
        if(!oracle) { throw std::runtime_error("cannot open probe oracle"); }
        auto const limit = std::stoul(argv[3]);
        json phases = json::array();
        bool all_outputs_match = true;
        double total_ms{};
        unsigned pending_phases{};
        std::string line;
        while(phases.size() < limit && std::getline(oracle, line))
        {
            auto const record = json::parse(line);
            if(record.contains("metadata")) { continue; }
            for(auto const& [name, value] : record.at("inputs").items()) { game.set(name, value.get<std::uint64_t>()); }
            auto before = queue_observation(native);
            auto const start = std::chrono::steady_clock::now();
            game.settle();
            auto const elapsed = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now()-start).count();
            total_ms += elapsed;
            auto after = queue_observation(native);
            if(after.at("pending_nodes") != 0 || after.at("deferred_states") != 0) { ++pending_phases; }
            json mismatches = json::array();
            try
            {
                for(auto const& [name, value] : record.at("outputs").items())
                {
                    auto const actual = game.read(name);
                    if(value.get<std::uint64_t>() != actual) { mismatches.push_back({{"port", name}, {"expected", value}, {"actual", actual}}); }
                }
                if(record.contains("pix_hex"))
                {
                    auto const actual = game.pixels();
                    if(record.at("pix_hex") != actual) { mismatches.push_back({{"port", "pix"}, {"expected", record.at("pix_hex")}, {"actual", actual}}); }
                }
            }
            catch(std::exception const& error) { mismatches.push_back({{"error", error.what()}}); }
            if(!mismatches.empty()) { all_outputs_match = false; }
            phases.push_back({{"phase", record.at("phase")}, {"inputs", record.at("inputs")}, {"milliseconds", elapsed},
                              {"before", before}, {"after", after}, {"mismatches", mismatches}});
            std::cout << "Diagnostic phase " << record.at("phase") << ": " << elapsed << " ms; pending "
                      << after.at("pending_nodes") << "; mismatches " << mismatches.size() << '\n' << std::flush;
        }
        json report{{"diagnostic_only", true}, {"all_compared_public_outputs_match", all_outputs_match},
                    {"phases", phases.size()}, {"total_settle_milliseconds", total_ms}, {"pending_event_phases", pending_phases},
                    {"queue_interpretation", "Digital SAV has no after-all models; pending tables after settle demonstrate incomplete event work. No budget is changed."},
                    {"observations", phases}};
        std::ofstream output(argv[4]);
        output << report.dump(2) << '\n';
        return all_outputs_match ? 0 : 1;
    }
    catch(std::exception const& error) { std::cerr << error.what() << '\n'; return 1; }
}
