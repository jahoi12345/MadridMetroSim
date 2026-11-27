import Foundation

/// The backend API. The simulator reaches a local server on
/// localhost:8000.
enum API {
    #if targetEnvironment(simulator)
    /// Debug builds can point at another server: `-apiBase http://localhost:8011` (a local, newer backend).
    static let base: URL = {
        #if DEBUG
        if let s = UserDefaults.standard.string(forKey: "apiBase"), let url = URL(string: s) { return url }
        #endif
        return URL(string: "http://localhost:8000")!
    }()
    #else
    static let base = URL(string: "http://localhost:8000")!
    #endif

    private static let session: URLSession = {
        let c = URLSessionConfiguration.default
        c.timeoutIntervalForRequest = 60 // each request sets its own, shorter, timeout
        c.waitsForConnectivity = false
        return URLSession(configuration: c)
    }()

    static var language: String { Locale.current.language.languageCode?.identifier == "es" ? "es" : "en" }

    /// GET `path` (with query items) and decode the JSON. Also returns the raw bytes, for the disk cache.
    /// `snakeCase` maps the server's snake_case keys onto camelCase properties (used by the newer models).
    static func get<T: Decodable>(_ type: T.Type, _ path: String, _ query: [String: String] = [:],
                                  snakeCase: Bool = false, timeout: TimeInterval = 15) async throws -> (T, Data) {
        var comps = URLComponents(url: base.appending(path: path), resolvingAgainstBaseURL: false)!
        let items = query.merging(["lang": language]) { a, _ in a }
        comps.queryItems = items.sorted { $0.key < $1.key }.map { URLQueryItem(name: $0.key, value: $0.value) }
        var request = URLRequest(url: comps.url!)
        request.timeoutInterval = timeout
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200 else {
            throw URLError(.badServerResponse)
        }
        let decoder = JSONDecoder()
        if snakeCase { decoder.keyDecodingStrategy = .convertFromSnakeCase }
        return (try decoder.decode(T.self, from: data), data)
    }
}

extension API {
    /// POST / DELETE with an optional JSON body; decodes the answer (snake_case keys).
    static func send<T: Decodable>(_ type: T.Type, _ method: String, _ path: String, query: [String: String] = [:],
                                   body: (any Encodable)? = nil, timeout: TimeInterval = 45) async throws -> T {
        var comps = URLComponents(url: base.appending(path: path), resolvingAgainstBaseURL: false)!
        comps.queryItems = query.merging(["lang": language]) { a, _ in a }.map { URLQueryItem(name: $0.key, value: $0.value) }
        var request = URLRequest(url: comps.url!)
        request.httpMethod = method
        request.timeoutInterval = timeout
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONEncoder().encode(body)
        }
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200 else { throw URLError(.badServerResponse) }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: data)
    }
}

/// Small JSON files kept on the phone, so the app opens with the network drawn before the server answers
/// (and without it).
enum DiskCache {
    private static var dir: URL { URL.cachesDirectory.appending(path: "api", directoryHint: .isDirectory) }

    static func save(_ data: Data, as name: String) {
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try? data.write(to: dir.appending(path: name), options: .atomic)
    }

    static func data(_ name: String) -> Data? { try? Data(contentsOf: dir.appending(path: name)) }

    /// When a file was saved.
    static func date(_ name: String) -> Date? {
        (try? FileManager.default.attributesOfItem(atPath: dir.appending(path: name).path()))?[.modificationDate] as? Date
    }

    static func load<T: Decodable>(_ type: T.Type, _ name: String) -> T? {
        guard let data = try? Data(contentsOf: dir.appending(path: name)) else { return nil }
        return try? JSONDecoder().decode(T.self, from: data)
    }
}
