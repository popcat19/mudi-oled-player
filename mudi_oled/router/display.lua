-- Write validated text frames to the GL-E750 UART on a fixed timeline.
local file = require 'eco.file'
local sys = require 'eco.sys'
local termios = require 'eco.termios'
local time = require 'eco.time'

local device, baud, filename = arg[1], tonumber(arg[2]), arg[3]
local audio_lead = tonumber(arg[4]) or 0
local stream = assert(io.open(filename, 'r'))
local fps, phases = assert(stream:read('*l')):match('^mudi%-oled%-v1 (%d+) (%d+)$')
fps, phases = tonumber(fps), tonumber(phases)
assert(fps and fps >= 1 and fps <= 30 and (phases == 1 or phases == 2), 'invalid frame header')
local frames = {}
for line in stream:lines() do
    assert(#line == 128 and not line:find('[^0-9a-f]'), 'invalid frame hex')
    local glyphs = line:gsub('..', function(pair)
        local byte = tonumber(pair, 16)
        local ascii = byte >= 32 and byte <= 126 and byte ~= 34 and byte ~= 92
        assert(ascii or byte == 0xA2 or byte == 0xAA or byte == 0xAB, 'invalid glyph byte')
        return string.char(byte)
    end)
    frames[#frames + 1] = '{"msg": "' .. glyphs .. '"}'
end
stream:close()
assert(#frames > 0 and #frames % phases == 0, 'incomplete frame stream')

local function write_frame(payload)
    local fd = assert(file.open(device, file.O_RDWR | file.O_NOCTTY))
    local original = assert(termios.tcgetattr(fd))
    local mode = original:clone()
    for _, flag in ipairs({termios.ECHO, termios.ICANON, termios.ECHOE, termios.ISIG}) do
        mode:clr_flag('l', flag)
    end
    mode:set_cc(termios.VMIN, 1)
    mode:set_speed(baud)
    assert(termios.tcsetattr(fd, termios.TCSANOW, mode))
    local count, err = file.write(fd, payload)
    termios.tcsetattr(fd, termios.TCSANOW, original)
    file.close(fd)
    assert(count == #payload, err or 'short UART write')
end

local function wait_until(deadline)
    local remaining = deadline - time.now()
    if remaining > 0 then time.sleep(remaining) end
end

local function playback()
    local interval = 1 / (fps * phases)
    local written, late, max_gap = 0, 0, 0
    write_frame('{"msg": "' .. string.rep(' ', 64) .. '"}')
    time.sleep(1.25)
    if audio_lead > 0 then
        print('Audio cue')
        time.sleep(audio_lead)
    end

    write_frame(frames[1])
    local start = time.now()
    local last_write = start
    written = 1
    print('Playback started')
    for index = 2, #frames do
        wait_until(start + (index - 1) * interval)
        if time.now() >= start + index * interval then
            late = late + 1
        else
            write_frame(frames[index])
            local now = time.now()
            max_gap = math.max(max_gap, now - last_write)
            last_write = now
            written = written + 1
        end
        if index % (fps * phases * 25) == 0 then
            print(string.format('%ds scheduled, %d writes, %d late', index // (fps * phases), written, late))
        end
    end
    wait_until(start + #frames * interval)
    print(string.format('%d/%d writes, %d late, %.2f s, max write gap %.1f ms',
        written, #frames, late, time.now() - start, max_gap * 1000))
end

io.stdout:setvbuf('line')
local failure
sys.signal(sys.SIGTERM, function() eco.unloop() end)
eco.run(function()
    local ok, err = pcall(playback)
    if not ok then failure = err end
    eco.unloop()
end)
if failure then error(failure) end
