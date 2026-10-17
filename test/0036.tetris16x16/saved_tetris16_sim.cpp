#include <phy_engine/phy_lab_wrapper/pe_sim.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

namespace
{
using json = nlohmann::json;
using logic = phy_engine::model::digital_node_statement_t;

// Reload the delivered physical artifact. Inspect logic_state directly: the
// numeric statistics writer intentionally cannot distinguish X/Z from zero.
struct saved_tetris
{
    phy_engine::phy_lab_wrapper::experiment experiment;
    phy_engine::phy_lab_wrapper::pe::circuit circuit;
    struct part { std::string id; unsigned low{}, width{1}; };
    std::map<std::string, std::vector<part>> inputs, outputs;

    explicit saved_tetris(std::filesystem::path const& path)
        : experiment(phy_engine::phy_lab_wrapper::experiment::load(path))
    {
        for(auto const& element : experiment.elements())
        {
            auto const& data = element.data();
            if(!data.contains("MachineLabel") && (!data.contains("Label") || !data["Label"].is_string())) { continue; }
            auto const model = data.value("ModelID", "");
            bool const input = model == "Logic Input" || model == "8bit Input";
            if(!input && model != "Logic Output" && model != "Eight Bit Display" && model != "8bit Display") { continue; }
            auto const label = data.value("MachineLabel", data.value("Label", ""));
            if(label.empty()) { continue; }
            auto const open = label.find('[');
            part port{element.identifier()};
            if(open != std::string::npos)
            {
                auto const close = label.find(']', open);
                if(close != label.size()-1) { throw std::runtime_error("malformed physical IO label: " + label); }
                auto const colon = label.find(':', open);
                if(colon == std::string::npos) { port.low = std::stoul(label.substr(open+1)); }
                else
                {
                    auto const high = std::stoul(label.substr(open+1, colon-open-1));
                    port.low = std::stoul(label.substr(colon+1));
                    if(high < port.low) { throw std::runtime_error("ascending physical IO is unsupported"); }
                    port.width = high-port.low+1;
                }
            }
            (input ? inputs : outputs)[label.substr(0, open)].push_back(std::move(port));
        }
        require_bits(inputs, "clk", 1); require_bits(inputs, "rst_n", 1); require_bits(inputs, "in", 7);
        require_bits(outputs, "pix", 256); require_bits(outputs, "lines", 8);
        require_bits(outputs, "game_over", 1); require_bits(outputs, "paused", 1);
        if(inputs.contains("random_bits")) { require_bits(inputs, "random_bits", 4); }
        else { require_bits(outputs, "rng_bits", 4); }
        for(auto const& [name, _] : inputs) { set(name, name == "rst_n" ? 1 : 0); }
        circuit = phy_engine::phy_lab_wrapper::pe::circuit::build_from(experiment);
        circuit.set_analyze_type(PHY_ENGINE_ANALYZE_TR);
        circuit.set_tr(1e-9, 1e-9);
        circuit.analyze();
    }

    static void require_bits(std::map<std::string, std::vector<part>> const& ports,
                             std::string const& name, unsigned width)
    {
        auto const found = ports.find(name);
        if(found == ports.end()) { throw std::runtime_error("missing physical IO: " + name); }
        std::vector<unsigned> counts(width);
        for(auto const& port : found->second)
        {
            for(unsigned bit = port.low; bit < port.low+port.width; ++bit)
            {
                if(bit >= width || ++counts[bit] != 1) { throw std::runtime_error("duplicate/out-of-range IO bit: " + name); }
            }
        }
        if(std::any_of(counts.begin(), counts.end(), [](unsigned n) { return n != 1; }))
        { throw std::runtime_error("incomplete physical IO: " + name); }
    }

    void set(std::string const& name, std::uint64_t value)
    {
        if(name == "random_bits" && !inputs.contains(name)) { return; } // Physical RNG is wired in the SAV.
        for(auto const& port : inputs.at(name))
        {
            if(port.low+port.width > 64) { throw std::runtime_error("input exceeds replay width"); }
            auto const mask = port.width == 64 ? ~std::uint64_t{} : (std::uint64_t{1} << port.width)-1;
            experiment.get_element(port.id).data()["Properties"][port.width == 1 ? "开关" : "十进制"] = (value >> port.low) & mask;
        }
    }

    void settle()
    {
        circuit.sync_inputs_from_pl(experiment);
        circuit.digital_clk();
    }

    bool bit(part const& port, unsigned pin) const
    {
        auto const state = circuit.logic_state(port.id, pin);
        if(state != logic::false_state && state != logic::true_state)
        { throw std::runtime_error("X/Z physical output " + port.id + " pin " + std::to_string(pin)); }
        return state == logic::true_state;
    }

    std::uint64_t read(std::string const& name) const
    {
        std::uint64_t value{};
        for(auto const& port : outputs.at(name))
        {
            if(port.low+port.width > 64) { throw std::runtime_error("use pixels() for wide framebuffer"); }
            for(unsigned pin{}; pin < port.width; ++pin)
            { if(bit(port, pin)) { value |= std::uint64_t{1} << (port.low+port.width-1-pin); } }
        }
        return value;
    }

    std::string pixels() const
    {
        std::array<unsigned, 256> values{};
        for(auto const& port : outputs.at("pix"))
        {
            for(unsigned pin{}; pin < port.width; ++pin)
            { values[port.low+port.width-1-pin] = bit(port, pin); }
        }
        constexpr char digits[] = "0123456789abcdef";
        std::string result(64, '0');
        for(unsigned group{}; group < 64; ++group)
        {
            unsigned value{};
            for(unsigned pin{}; pin < 4; ++pin) { value |= values[group*4+pin] << pin; }
            result[63-group] = digits[value];
        }
        return result;
    }
};
}

int main(int argc, char** argv)
{
    try
    {
        if(argc != 5 || std::string(argv[1]) != "--compare")
        { throw std::runtime_error("usage: saved_tetris16_sim --compare TETRIS.sav IVERILOG_ORACLE.jsonl REPORT.json"); }
        saved_tetris game(argv[2]);
        std::ifstream oracle(argv[3]);
        if(!oracle) { throw std::runtime_error("cannot open independent Tetris RTL oracle"); }
        std::string line;
        std::uint64_t phases{}, pixel_checks{}, status_checks{}, digest{14695981039346656037ull};
        std::set<unsigned> rng_words;
        std::set<std::string> distinct_frames;
        bool saw_pause{}, saw_game_over{}, saw_lines{};
        while(std::getline(oracle, line))
        {
            if(line.empty()) { continue; }
            auto const record = json::parse(line);
            if(record.contains("metadata")) { continue; }
            for(auto const& [name, value] : record.at("inputs").items()) { game.set(name, value.get<std::uint64_t>()); }
            game.settle();
            for(auto const& [name, value] : record.at("outputs").items())
            {
                auto const expected = value.get<std::uint64_t>(), actual = game.read(name);
                if(expected != actual)
                { throw std::runtime_error("phase " + std::to_string(phases) + ": " + name + "=" + std::to_string(actual) +
                                           ", independent RTL=" + std::to_string(expected)); }
                for(auto const& part : game.outputs.at(name)) { status_checks += part.width; }
                digest = (digest ^ actual) * 1099511628211ull;
                if(name == "rng_bits") { rng_words.insert(static_cast<unsigned>(actual)); }
                if(name == "paused" && actual) { saw_pause = true; }
                if(name == "game_over" && actual) { saw_game_over = true; }
                if(name == "lines" && actual) { saw_lines = true; }
            }
            if(record.value("initial_setup", false))
            {
                if(phases != 0 || record.at("inputs").at("clk") != 0 || record.at("inputs").at("rst_n") != 1)
                { throw std::runtime_error("unspecified startup is allowed only before first bootstrap clock"); }
                ++phases; continue;
            }
            auto const expected = record.at("pix_hex").get<std::string>();
            if(expected.size() != 64) { throw std::runtime_error("oracle pixel hex must have exactly 64 digits"); }
            auto const actual = game.pixels();
            if(expected != actual)
            {
                unsigned nibble{};
                while(nibble < 64 && expected[nibble] == actual[nibble]) { ++nibble; }
                throw std::runtime_error("phase " + std::to_string(phases) + " pixel mismatch at nibble " + std::to_string(nibble) +
                                         ": loaded-SAV=" + actual + ", independent RTL=" + expected);
            }
            pixel_checks += 256;
            distinct_frames.insert(actual);
            for(unsigned char ch : actual) { digest = (digest ^ ch) * 1099511628211ull; }
            ++phases;
            if(phases % 1024 == 0) { std::cout << "Reloaded Tetris SAV compared " << phases << " phases\n" << std::flush; }
        }
        if(phases < 256) { throw std::runtime_error("oracle is too short for saved-circuit acceptance"); }
        if(distinct_frames.size() < 12) { throw std::runtime_error("trace did not exercise enough changing public frames"); }
        if(!rng_words.empty() && rng_words.size() < 14) { throw std::runtime_error("physical RNG did not vary across its cycle"); }
        json report{{"passed", true}, {"phases", phases}, {"pixel_bit_checks", pixel_checks},
                    {"status_bit_checks", status_checks}, {"distinct_frames", distinct_frames.size()},
                    {"physical_rng_words", rng_words}, {"saw_pause", saw_pause},
                    {"saw_game_over", saw_game_over}, {"saw_cleared_lines", saw_lines},
                    {"trace_digest", digest}, {"comparison", "all public pixels/status using exact binary logic_state; X/Z rejected"}};
        std::ofstream output(argv[4]);
        if(!output) { throw std::runtime_error("cannot write acceptance report"); }
        output << report.dump(2) << '\n';
        std::cout << "Reloaded Tetris SAV / independent Icarus oracle PASS\n" << report.dump() << '\n';
        return 0;
    }
    catch(std::exception const& error) { std::cerr << error.what() << '\n'; return 1; }
}
