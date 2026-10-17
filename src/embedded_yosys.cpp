#include "embedded_yosys.h"
#include "yosys_netlist.h"
#include "physicslab_extract.h"

#include <phy_engine/netlist/netlist.h>
#include <phy_engine/phy_lab_wrapper/ff_complement.h>

#include <cctype>
#include <algorithm>
#include <array>
#include <fstream>
#include <iostream>
#include <memory>
#include <mutex>
#include <sstream>
#include <stdexcept>
#include <string_view>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include "kernel/yosys.h"
#include "backends/verilog/verilog_backend.h"
#include "embedded_yosys_techmap.h"

#ifndef YOSYS_LINK_ABC
#error "The embedded synthesis backend requires ABC linked into Yosys"
#endif

namespace
{
    bool identifier_start(unsigned char character)
    { return std::isalpha(character) != 0 || character == '_' || character == '$'; }

    bool identifier_continue(unsigned char character)
    { return std::isalnum(character) != 0 || character == '_' || character == '$'; }

    bool plain_identifier(std::string_view name)
    {
        if(name.empty() || !identifier_start(static_cast<unsigned char>(name.front())) || name.front() == '$') { return false; }
        for(auto character: name)
        {
            if(!identifier_continue(static_cast<unsigned char>(character))) { return false; }
        }
        return Yosys::VERILOG_BACKEND::verilog_keywords().count(std::string(name)) == 0;
    }

    struct identifier_token
    {
        std::size_t begin{};
        std::size_t end{};
        bool escaped{};
    };

    std::vector<identifier_token> identifiers(std::string const& source)
    {
        std::vector<identifier_token> tokens{};
        std::size_t index{};
        while(index < source.size())
        {
            if(source.compare(index, 2, "//") == 0)
            {
                auto const end = source.find('\n', index + 2);
                index = end == std::string::npos ? source.size() : end + 1;
            }
            else if(source.compare(index, 2, "/*") == 0)
            {
                auto const end = source.find("*/", index + 2);
                if(end == std::string::npos) { throw std::runtime_error("embedded Yosys emitted an unterminated comment"); }
                index = end + 2;
            }
            else if(source[index] == '"')
            {
                bool closed{};
                ++index;
                while(index < source.size())
                {
                    auto const character = source[index++];
                    if(character == '\\')
                    {
                        if(index < source.size()) { ++index; }
                    }
                    else if(character == '"')
                    {
                        closed = true;
                        break;
                    }
                }
                if(!closed) { throw std::runtime_error("embedded Yosys emitted an unterminated string"); }
            }
            else if(source[index] == '\\')
            {
                auto const begin = index++;
                while(index < source.size() && std::isspace(static_cast<unsigned char>(source[index])) == 0) { ++index; }
                if(index == begin + 1) { throw std::runtime_error("embedded Yosys emitted an empty escaped identifier"); }
                tokens.push_back({begin, index, true});
            }
            else if(identifier_start(static_cast<unsigned char>(source[index])))
            {
                auto const begin = index++;
                while(index < source.size() && identifier_continue(static_cast<unsigned char>(source[index]))) { ++index; }
                tokens.push_back({begin, index, false});
            }
            else { ++index; }
        }
        return tokens;
    }

    std::string normalize_identifiers(std::string const& source, std::string& top)
    {
        auto const tokens = identifiers(source);
        std::unordered_set<std::string> reserved{};
        for(auto const& token: tokens)
        {
            if(!token.escaped) { reserved.insert(source.substr(token.begin, token.end - token.begin)); }
        }
        std::unordered_map<std::string, std::string> names{};
        std::size_t sequence{};
        std::size_t previous{};
        std::string result{};
        result.reserve(source.size());
        for(auto const& token: tokens)
        {
            if(!token.escaped) { continue; }
            auto const original = source.substr(token.begin + 1, token.end - token.begin - 1);
            auto [it, inserted] = names.try_emplace(original);
            if(inserted)
            {
                if(plain_identifier(original)) { it->second = original; }
                else
                {
                    do { it->second = "__pe_yosys_escaped_" + std::to_string(sequence++); }
                    while(reserved.contains(it->second));
                    reserved.insert(it->second);
                }
            }
            result.append(source, previous, token.begin - previous);
            result.append(it->second);
            previous = token.end;
        }
        result.append(source, previous, source.size() - previous);
        if(auto const it = names.find(top); it != names.end()) { top = it->second; }
        return result;
    }

    struct saved_design_scope
    {
        std::string name{};
        Yosys::RTLIL::Design* previous{};
        bool existed{};

        saved_design_scope(std::string key, Yosys::RTLIL::Design* design): name(std::move(key))
        {
            auto [it, inserted] = Yosys::saved_designs.try_emplace(name, design);
            existed = !inserted;
            if(existed)
            {
                previous = it->second;
                it->second = design;
            }
        }

        ~saved_design_scope()
        {
            if(existed) { Yosys::saved_designs[name] = previous; }
            else { Yosys::saved_designs.erase(name); }
        }
    };

    struct temporary_abc_library
    {
        std::filesystem::path directory{Yosys::make_temp_dir()};
        ~temporary_abc_library()
        {
            std::error_code error{};
            std::filesystem::remove_all(directory, error);
        }

        std::filesystem::path write(bool allow_mux) const
        {
            auto const path = directory / "physicslab.genlib";
            std::ofstream output(path, std::ios::binary);
            if(!output) { throw std::runtime_error("cannot create temporary PhysicsLab ABC library"); }
            std::istringstream library(embedded_physicslab_genlib);
            std::string line{};
            while(std::getline(library, line))
            {
                if(!allow_mux && line.starts_with("GATE MUX")) { continue; }
                output << line << '\n';
            }
            output.close();
            if(!output) { throw std::runtime_error("cannot write temporary PhysicsLab ABC library"); }
            return path;
        }
    };

    std::mutex synthesis_mutex{};

    enum class abc_strategy { fast, standard, rewrite_area, exact_area, resub_area };

    struct synthesis_candidate
    {
        char const* name{};
        std::uint8_t level{};
        bool fast_coarse{};
        bool preserve_fsm_encoding{};
        bool aggressive_sharing{};
        bool arithmetic_cells{};
        abc_strategy mapping{};
    };

    // Retain bounded alternatives that reduce physical models on at least
    // one benchmark; the measured physical cost selects the final result.
    constexpr std::array candidates{
        synthesis_candidate{"fast", 1, true, false, false, false, abc_strategy::fast},
        synthesis_candidate{"standard", 2, false, false, false, false, abc_strategy::standard},
        synthesis_candidate{"shared-full-adder", 3, false, false, true, true, abc_strategy::standard},
        synthesis_candidate{"fast-dag-choice", 3, true, false, false, false, abc_strategy::standard},
        synthesis_candidate{"rtl-encoding-full-adder", 3, false, true, false, true, abc_strategy::standard},
        synthesis_candidate{"shared-full-adder-area", 4, false, false, true, true, abc_strategy::rewrite_area},
        synthesis_candidate{"shared-full-adder-exact-area", 4, false, false, true, true, abc_strategy::exact_area},
        synthesis_candidate{"fast-resub-area", 4, true, false, false, false, abc_strategy::resub_area},
        synthesis_candidate{"shared-full-adder-resub-area", 4, false, false, true, true, abc_strategy::resub_area},
    };

    void measure_graph(embedded_yosys_result& result,
                       phy_engine::netlist::netlist const& netlist,
                       yosys_netlist_result const& imported)
    {
        using node=phy_engine::model::node_t;
        using model=phy_engine::model::model_base;
        auto const folded=phy_engine::phy_lab_wrapper::pe_to_pl::detail::complementary_ff_inverters(netlist);
        std::unordered_map<model const*,node const*> complementary;
        std::unordered_map<node const*,node const*> aliases;
        for(auto const& [inverter,ff]:folded)
        {
            auto* output=inverter->ptr->generate_pin_view().pins[1].nodes;
            auto [it,inserted]=complementary.try_emplace(ff,output);
            (void)inserted;
            aliases.emplace(output,it->second);
        }
        auto root=[&](node const* n) { auto it=aliases.find(n); return it==aliases.end() ? n : it->second; };
        std::unordered_map<node const*,std::size_t> degrees;
        for(auto const& block:netlist.models)
        {
            for(auto* m=block.begin; m!=block.curr; ++m)
            {
                if(m->type!=phy_engine::model::model_type::normal || !m->ptr || folded.contains(m)) { continue; }
                auto const pins=m->ptr->generate_pin_view();
                for(std::size_t i{}; i<pins.size; ++i)
                { if(auto* n=pins.pins[i].nodes) { ++degrees[root(n)]; } }
            }
        }
        for(auto const& [ff,n]:complementary) { (void)ff; ++degrees[n]; }
        for(auto const& port:imported.ports) { if(port.node) { ++degrees[root(port.node)]; } }
        for(auto const& [n,degree]:degrees)
        {
            (void)n;
            if(degree>0) { result.estimated_wires+=degree-1; }
            result.max_net_degree=std::max(result.max_net_degree,degree);
        }
    }
}

static embedded_yosys_result synthesize_candidate(
    std::filesystem::path const& input,
    std::optional<std::string> const& top,
    synthesis_candidate const& candidate)
{
    auto const absolute_input = std::filesystem::canonical(input);
    if(!std::filesystem::is_regular_file(absolute_input)) { throw std::runtime_error("Verilog input is not a regular file"); }
    if(top && !plain_identifier(*top)) { throw std::runtime_error("the explicit top must be a plain Verilog module identifier"); }
    std::ifstream input_stream(absolute_input, std::ios::binary);
    if(!input_stream) { throw std::runtime_error("cannot open Verilog input: " + absolute_input.string()); }

    Yosys::yosys_setup();
    std::ostringstream diagnostics{};
    auto log_scope = Yosys::logger().sink_scope();
    Yosys::logger().add_sink<Yosys::StreamLogSink>(diagnostics);
    Yosys::logger().add_sink<Yosys::StderrLogSink>(false);
    auto error_scope = Yosys::logger().error_throw_scope();
    try
    {
        Yosys::RTLIL::Design design{};
        Yosys::Frontend::frontend_call(
            &design, &input_stream, absolute_input.string(),
            std::vector<std::string>{"verilog", "-sv", "-I" + absolute_input.parent_path().string()});

        // Load technology mapping from bytes compiled into this executable.
        // No runtime installation directory or external library file is read.
        auto mapping = std::make_unique<Yosys::RTLIL::Design>();
        std::istringstream mapping_stream(embedded_yosys_techmap);
        // Match TechmapPass's own loader: internal $fa/$lcu/$pos instances must
        // be treated as built-in cells rather than inferred black boxes.
        Yosys::Frontend::frontend_call(mapping.get(), &mapping_stream, "<embedded-techmap.v>",
                                      std::vector<std::string>{"verilog", "-nooverwrite", "-noblackbox", "-icells"});
        saved_design_scope saved_mapping("phy_engine_builtin_techmap", mapping.get());
        auto physical_mapping = std::make_unique<Yosys::RTLIL::Design>();
        std::istringstream physical_stream(embedded_physicslab_techmap);
        Yosys::Frontend::frontend_call(physical_mapping.get(), &physical_stream, "<embedded-physicslab-techmap.v>",
                                      std::vector<std::string>{"verilog", "-nooverwrite", "-noblackbox", "-icells"});
        saved_design_scope saved_physical_mapping("phy_engine_physicslab_techmap", physical_mapping.get());

        auto run = [&](std::vector<std::string> command) { Yosys::Pass::call(&design, std::move(command)); };
        temporary_abc_library physical_library{};
        auto const library_path = physical_library.write(candidate.fast_coarse).generic_string();
        if(library_path.find_first_of("\"\r\n") != std::string::npos)
        {
            throw std::runtime_error("the ABC temporary directory cannot contain quotes or newlines");
        }
        auto const read_physical_library = "read_library \"" + library_path + "\"; ";
        if(candidate.fast_coarse)
        {
            std::vector<std::string> hierarchy{"hierarchy", "-check"};
            if(top)
            {
                hierarchy.push_back("-top");
                hierarchy.push_back(*top);
            }
            else { hierarchy.push_back("-auto-top"); }
            run(std::move(hierarchy));
            run({"proc"});
            run({"flatten"});
            run({"opt", "-fast"});
            run({"memory", "-nomap"});
        }
        else
        {
            std::vector<std::string> synth{"synth", "-flatten", "-run", "begin:fine"};
            // Try the RTL's own state encoding as an area alternative to the
            // default FSM extraction/recode (normally one-hot for small FSMs).
            if(candidate.preserve_fsm_encoding) { synth.push_back("-nofsm"); }
            if(top)
            {
                synth.push_back("-top");
                synth.push_back(*top);
            }
            else { synth.push_back("-auto-top"); }
            // The end label is exclusive: begin:fine runs begin and coarse.
            run(std::move(synth));
        }
        if(candidate.aggressive_sharing)
        {
            // share.cc bounds both resource merges and activation patterns.
            run({"share", "-aggressive", "-limit", candidate.level == 3 ? "64" : "256", "-pattern-limit", "256"});
            run({"opt", "-full"});
        }
        for(auto const& command: std::vector<std::vector<std::string>>{
                {"opt", "-fast", "-full"}, {"memory_map"}, {"opt", "-full"}})
        {
            run(command);
        }
        if(candidate.arithmetic_cells)
        {
            auto const primitive_name = Yosys::RTLIL::escape_id("PE_FULL_ADDER");
            if(design.module(primitive_name) != nullptr) { throw std::runtime_error("PE_FULL_ADDER is reserved for PhysicsLab technology mapping"); }
            auto* primitive = physical_mapping->module(primitive_name);
            if(primitive == nullptr) { throw std::runtime_error("embedded PhysicsLab Full Adder definition is missing"); }
            design.add(primitive->clone());
            run({"techmap", "-map", "%phy_engine_physicslab_techmap"});
        }
        run({"techmap", "-map", "%phy_engine_builtin_techmap"});
        run({"opt", "-fast"});
        if(candidate.mapping == abc_strategy::fast)
        {
            // This pinned Yosys removed abc -fast. An inline script uses ABC's
            // strash/dc2/map commands without reading a runtime script file.
            run({"abc", "-script", "+" + read_physical_library + "strash;dc2;map"});
        }
        else if(candidate.mapping == abc_strategy::rewrite_area)
        {
            // Fixed rewrite rounds followed by area-only mapping (map -a).
            // Registers stay outside ABC, preserving every clock boundary.
            run({"abc", "-g", "AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT", "-script",
                 "+" + read_physical_library + "strash;balance;rewrite;refactor;balance;rewrite;rewrite,-z;balance;refactor,-z;rewrite,-z;balance;dc2;dch,-f;map,-a"});
        }
        else if(candidate.mapping == abc_strategy::resub_area)
        {
            // Two bounded 12-input AIG resubstitution rounds, with at most
            // three added nodes and an ODC fanout depth of two. Mapping uses
            // bounded priority cuts/area rounds; all registers stay outside ABC.
            run({"abc", "-g", "AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT", "-script",
                 "+" + read_physical_library + "strash;dc2;resub -K 12 -N 3 -F 2;rewrite -z;refactor -z;resub -K 12 -N 3 -F 2;strash;&get -n;&dch -C 500;&nf -a -F 6 -A 12 -C 32;&put"});
        }
        else if(candidate.mapping == abc_strategy::exact_area)
        {
            // ABC's nf mapper bounds priority cuts, area-flow rounds and
            // exact-area rounds. The graph stays combinational: no retiming.
            run({"abc", "-g", "AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT", "-script",
                 "+" + read_physical_library + "strash;&get -n;&fraig -x;&put;dc2;strash;&get -n;&dch -C 500;&nf -a -F 4 -A 8 -C 24;&put"});
        }
        else
        {
            // Same rewrite/mapping sequence as the pinned ABC default, with
            // the PhysicsLab unit-element cost table loaded after extraction.
            run({"abc", "-g", "AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT", "-script",
                 "+" + read_physical_library + "strash; &get -n; &fraig -x; &put; scorr; dc2; strash; &get -n; &dch -f; &nf; &put"});
        }
        run({"opt", "-fast"});
        // Preserve FF enables/reset metadata for direct physical-cell mapping.
        // dffunmap would replace each enable by a feedback mux before import.
        run({"opt_clean"});
        if(candidate.level >= 3)
        {
            // Pack exact binary two-/three-input functions after DAG mapping.
            // This preserves shared fanout and every sequential boundary.
            (void)extract_physicslab_cells(design);
            run({"opt_clean"});
        }
        run({"check", "-assert"});
        auto* module = design.top_module();
        if(module == nullptr) { throw std::runtime_error("embedded Yosys did not select a top module"); }
        embedded_yosys_result result{};
        result.top = Yosys::RTLIL::unescape_id(module->name);
        for(auto* cell: module->cells())
        {
            if(cell->type == Yosys::RTLIL::escape_id("$scopeinfo")) { continue; }
            ++result.cells;
            ++result.cell_types[cell->type.str()];
        }
        std::ostringstream json{};
        Yosys::Backend::backend_call(&design, &json, "<embedded-netlist.json>", std::vector<std::string>{"json"});
        result.netlist_json = json.str();
        std::ostringstream output{};
        Yosys::Backend::backend_call(&design, &output, "<embedded-synthesized.v>", std::vector<std::string>{"verilog", "-noattr"});
        auto debug_top = result.top;
        result.verilog = normalize_identifiers(output.str(), debug_top);
        return result;
    }
    catch(Yosys::log_cmd_error_exception const&)
    {
        auto text = diagnostics.str();
        if(text.size() > 8192u) { text.erase(0, text.size() - 8192u); }
        throw std::runtime_error("embedded Yosys synthesis failed:\n" + text);
    }
}

embedded_yosys_result synthesize_with_embedded_yosys(
    std::filesystem::path const& input,
    std::optional<std::string> const& top,
    std::uint8_t optimization_level)
{
    // Yosys registries and integrated ABC use process-global state. Helpers
    // run under this one lock; candidate synthesis never recursively locks it.
    std::lock_guard lock(synthesis_mutex);
    if(optimization_level < 1 || optimization_level > 4)
    {
        throw std::runtime_error("embedded Yosys optimization level must be 1..4");
    }
    std::optional<embedded_yosys_result> best{};
    for(auto const& configuration: candidates)
    {
        if(configuration.level > optimization_level) { continue; }
        try
        {
            auto candidate = synthesize_candidate(input, top, configuration);
            // Import only measures conversion cost. Parsing and every logic
            // optimization remain in Yosys; the winning original JSON is
            // returned for the caller's final import and export.
            phy_engine::netlist::netlist measured{};
            auto const imported = import_yosys_netlist(measured, candidate.netlist_json, candidate.top);
            candidate.selected_level = configuration.level;
            candidate.selected_candidate = configuration.name;
            candidate.physical_models = imported.models -
                phy_engine::phy_lab_wrapper::pe_to_pl::detail::complementary_ff_inverters(measured).size();
            measure_graph(candidate, measured, imported);
            auto cost = [](embedded_yosys_result const& value)
            { return std::tuple(value.physical_models, value.estimated_wires, value.max_net_degree); };
            if(!best || cost(candidate) < cost(*best))
            {
                best = std::move(candidate);
            }
        }
        catch(std::exception const& error)
        {
            if(!best) { throw; }
            std::cerr << "[embedded Yosys] candidate " << configuration.name
                      << " failed; retaining the successful smaller profile: " << error.what() << '\n';
        }
    }
    return std::move(*best);
}
